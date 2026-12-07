"""Bounded retries for derived work projections; original events remain authoritative."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import time

from .work_files import checkout_key


def install(runtime):
    runtime.db.execute("CREATE TABLE IF NOT EXISTS work_capture_pending("
        "project TEXT NOT NULL,event_id TEXT NOT NULL,checkout_key TEXT NOT NULL,workspace TEXT NOT NULL,"
        "capture_digest TEXT NOT NULL,capture TEXT NOT NULL,created REAL NOT NULL,"
        "attempts INTEGER NOT NULL DEFAULT 0,next_try REAL NOT NULL DEFAULT 0,last_error TEXT,"
        "PRIMARY KEY(project,event_id))")
    runtime.db.execute("CREATE INDEX IF NOT EXISTS work_capture_due ON work_capture_pending(project,next_try,created)")


def _capture_digest(event):
    from .runtime import digest
    return event["capture_digest"] or digest(json.loads(event["payload"]))


def original_workspace(runtime, project, event_id):
    """Resolve a missing queue's original checkout without borrowing another project path."""
    event = runtime.db.execute("SELECT * FROM events WHERE project=? AND id=?", (project, event_id)).fetchone()
    if event is None:
        return None
    recorded = runtime.db.execute("SELECT checkout_key FROM work_event_checkouts WHERE project=? AND event_id=?",
                                   (project, event_id)).fetchone()
    key = recorded[0] if recorded else None
    job = runtime.db.execute("SELECT * FROM work_capture_pending WHERE project=? AND event_id=?",
                             (project, event_id)).fetchone()
    try:
        if job:
            workspace = job["workspace"]
            if (not isinstance(workspace, str) or not Path(workspace).is_absolute()
                    or job["capture_digest"] != _capture_digest(event)
                    or checkout_key(workspace) != job["checkout_key"]
                    or key is not None and key != job["checkout_key"]):
                return None
            return workspace
        payload = json.loads(event["payload"])
        workspace = payload.get("cwd", payload.get("workspace"))
        if workspace is not None:
            if not isinstance(workspace, str) or not workspace or not Path(workspace).is_absolute():
                return None
            observed = checkout_key(workspace)
            if key is not None:
                return workspace if key == observed else None
        elif key is None:
            return None
        for row in runtime.db.execute("SELECT path FROM project_paths WHERE project=? ORDER BY path", (project,)):
            try:
                if checkout_key(row[0]) == (observed if workspace is not None else key):
                    return workspace if workspace is not None else row[0]
            except (OSError, ValueError, RuntimeError):
                continue
    except (OSError, ValueError, TypeError, RuntimeError):
        return None
    return None


def projection_links(event, key, projection):
    """Accept only internal bounded observations bound to the original evidence."""
    from .runtime import ContractError
    if (not isinstance(projection, dict) or projection.get("version") not in {1, 2}
            or projection.get("capture_digest") != _capture_digest(event)
            or projection.get("checkout_key") != key or type(projection.get("complete")) is not bool
            or not isinstance(projection.get("links"), list) or len(projection["links"]) > 16):
        raise ContractError("work projection identity changed")
    keys = projection.get("checkout_keys", [key]) if projection["version"] == 2 else [key]
    if (not isinstance(keys, list) or not 1 <= len(keys) <= 9 or key not in keys
            or any(not isinstance(item, str) or len(item) != 64
                   or any(char not in "0123456789abcdef" for char in item) for item in keys)
            or len(set(keys)) != len(keys)):
        raise ContractError("work projection roots changed")
    for link in projection["links"]:
        if not isinstance(link, dict):
            raise ContractError("invalid work projection link")
        path = link.get("relative_path")
        if (not isinstance(path, str) or not path or len(path) > 2000 or "\\" in path or "\0" in path
                or Path(path).is_absolute() or any(part in {"", ".", ".."} for part in path.split("/"))
                or link.get("path_key") != os.path.normcase(path) or link.get("checkout_key") not in keys
                or link.get("relation") not in {"read_target", "write_target", "observed_target"}
                or not isinstance(link.get("version"), dict)):
            raise ContractError("invalid work projection link")
    return projection["links"]


def legacy_projection(runtime, project, event, workspace, *, raw=None, infer_targets=True):
    """Missing original file metadata stays unknown; recovery never samples T2 as T1."""
    key = checkout_key(workspace)
    links = [dict(row) for row in runtime.db.execute(
        "SELECT relative_path,path_key,checkout_key,relation,version FROM work_file_links "
        "WHERE project=? AND event_id=? ORDER BY checkout_key,path_key,relation LIMIT 17",
        (project, event["id"]))]
    for link in links:
        link["version"] = json.loads(link["version"])
    if not links and infer_targets:
        links = runtime._work_file_projection(project, event, workspace, raw=raw, observe_version=False)
        # Without a frozen original multi-root receipt, newly added bindings
        # cannot establish old file facts. Only the original checkout is known.
        links = [link for link in links if link["checkout_key"] == key]
    return {"version": 2, "checkout_key": key, "checkout_keys": sorted({key, *(link["checkout_key"] for link in links)}),
            "capture_digest": _capture_digest(event),
            "links": links,
            "complete": event["type"] in {"Stop", "UserPromptSubmit", "PublicMessageSegment"}}


def recorded_projection(runtime, project, event, workspace):
    """Replay only original observations, never reinterpret an old callback."""
    from .runtime import ContractError
    job = runtime.db.execute("SELECT capture,capture_digest,checkout_key FROM work_capture_pending "
                             "WHERE project=? AND event_id=?", (project, event["id"])).fetchone()
    key = checkout_key(workspace)
    if job:
        if job["capture_digest"] != _capture_digest(event) or job["checkout_key"] != key:
            raise ContractError("work recovery source changed")
        projection = json.loads(job["capture"]).get("file_projection")
        if projection is not None:
            projection_links(event, key, projection)
            return projection
    return legacy_projection(runtime, project, event, workspace, infer_targets=False)


def register(runtime, project, event_id, workspace, raw=None, *, pending=True, projection=None):
    """Retain trusted checkout and bounded public input outside projection rollback."""
    from .runtime import ContractError, clean, encode
    if not runtime.config["work_memory"]["enabled"]:
        return None
    event = runtime.db.execute("SELECT * FROM events WHERE project=? AND id=?",
                               (project, event_id)).fetchone()
    if not event or event["type"] not in {"PreToolUse", "PostToolUse", "Stop", "UserPromptSubmit", "PublicMessageSegment"}:
        return None
    event = dict(event)
    key = checkout_key(workspace)
    previous = runtime.db.execute("SELECT checkout_key FROM work_event_checkouts WHERE project=? AND event_id=?",
                                   (project, event_id)).fetchone()
    if previous and previous[0] != key:
        raise ContractError("work capture checkout changed")
    if projection is None and previous:
        projection = recorded_projection(runtime, project, event, workspace)
    runtime.db.execute("INSERT OR IGNORE INTO work_event_checkouts VALUES(?,?,?)", (project, event_id, key))
    if projection is None:
        links = runtime._work_file_projection(project, event, workspace, raw=raw)
        projection = {"version": 2, "checkout_key": key,
                      "checkout_keys": sorted({key, *(link["checkout_key"] for link in links)}),
                      "capture_digest": _capture_digest(event), "complete": True, "links": links}
    projection_links(event, key, projection)
    if not pending:
        return projection
    capture = {}
    field = {"Stop": "last_assistant_message", "UserPromptSubmit": "prompt"}.get(event["type"])
    if field and isinstance(raw, dict) and isinstance(raw.get(field), str):
        text = clean(raw[field])
        capture[field] = text[:65536]
        for name in ("completion", "capture_coverage", field + "_truncated"):
            if name in raw:
                capture[name] = clean(raw[name])
        if len(text) > 65536:
            capture[field + "_truncated"] = True
        if len(encode(capture)) > 100000:
            capture = {field: text[:65536], field + "_truncated": True}
    # The bounded plan contains paths and observed metadata, never tool text,
    # credentials or permission. Preserve it outside the projection savepoint.
    capture["file_projection"] = projection
    if len(encode(capture)) > 150000:
        # Preserve original file observations first. Escaping a public string
        # may need more storage than its character count suggests.
        if field and isinstance(capture.get(field), str):
            text = capture[field]
            capture[field + "_truncated"] = True
            low, high = 0, len(text)
            while low < high:
                middle = (low + high + 1) // 2
                capture[field] = text[:middle]
                if len(encode(capture)) <= 150000:
                    low = middle
                else:
                    high = middle - 1
            capture[field] = text[:low]
        if len(encode(capture)) > 150000:
            raise ContractError("work recovery capture exceeds bounded storage")
    runtime.db.execute("INSERT OR IGNORE INTO work_capture_pending("
        "project,event_id,checkout_key,workspace,capture_digest,capture,created) VALUES(?,?,?,?,?,?,?)",
        (project, event_id, key, str(Path(workspace).resolve()),
         _capture_digest(event), encode(capture), time.time()))
    return projection


def complete(runtime, project, event_id):
    runtime.db.execute("DELETE FROM work_capture_pending WHERE project=? AND event_id=?", (project, event_id))


def failed(runtime, project, event_id, error):
    # Store a stable error class, never a raw tool output or private exception text.
    runtime.db.execute("UPDATE work_capture_pending SET attempts=attempts+1,"
        "next_try=?+min(300,2 << min(attempts,7)),last_error=? WHERE project=? AND event_id=?",
        (time.time(), type(error).__name__, project, event_id))


def restore(runtime, project, event_id, workspace, *, raw=None, reindex=False):
    """Return completed, not_applicable or deferred without confusing a disabled channel with success."""
    from .runtime import ContractError
    from .public_observations import observed_public
    from .review_evidence import available_event_sql
    if not runtime.db.in_transaction:
        raise ContractError("work restoration requires an existing write transaction")
    event = runtime.db.execute(f"SELECT e.*, {available_event_sql('e')} AS source_available FROM events e "
                               "WHERE project=? AND id=?", (project, event_id)).fetchone()
    if event is None:
        raise ContractError("work recovery source missing")
    event = dict(event)
    if not event.pop("source_available"):
        if reindex:
            memory = "SELECT id FROM work_memories WHERE project=? AND event_id=?"
            runtime.db.execute(f"DELETE FROM work_memory_fts WHERE project=? AND id IN ({memory})",
                               (project, project, event_id))
            runtime.db.execute(f"DELETE FROM work_index_pending WHERE project=? AND memory_id IN ({memory})",
                               (project, project, event_id))
        complete(runtime, project, event_id)
        return {"status": "not_applicable", "reason": "source_invalidated", "indexed": False, "reindexed": False}
    job = runtime.db.execute("SELECT * FROM work_capture_pending WHERE project=? AND event_id=?",
                             (project, event_id)).fetchone()
    capture = {}
    if job:
        if _capture_digest(event) != job["capture_digest"]:
            raise ContractError("work recovery source changed")
        if checkout_key(job["workspace"]) != job["checkout_key"]:
            raise ContractError("work recovery checkout changed")
        workspace, capture = job["workspace"], json.loads(job["capture"])
    key = checkout_key(workspace)
    recorded = runtime.db.execute("SELECT checkout_key FROM work_event_checkouts WHERE project=? AND event_id=?",
                                   (project, event_id)).fetchone()
    if recorded and recorded[0] != key:
        raise ContractError("work recovery checkout changed")
    existing = runtime.db.execute("SELECT id,source_hash,workspace_key,body FROM work_memories WHERE project=? AND event_id=?",
                                   (project, event_id)).fetchone()
    if existing and existing["source_hash"] == _capture_digest(event):
        if existing["workspace_key"] != key:
            raise ContractError("work recovery checkout changed")
        if reindex:
            links = [dict(row) for row in runtime.db.execute(
                "SELECT relative_path FROM work_file_links WHERE project=? AND event_id=?", (project, event_id))]
            runtime._work_index(project, existing["id"], json.loads(existing["body"]), links)
        complete(runtime, project, event_id)
        return {"status": "completed", "memory_id": existing["id"], "indexed": False,
                "already_captured": True, "reindexed": reindex}
    from .tool_event_input import logical_payload

    payload = json.loads(logical_payload(runtime.db, project, event_id, event["payload"]))
    observed = dict(payload)
    if isinstance(raw, dict):
        # Only trusted public capture is supplied by the phase recovery queue.
        observed.update({key: value for key, value in raw.items() if key in {
            "last_assistant_message", "prompt", "completion", "capture_coverage",
            "last_assistant_message_truncated", "prompt_truncated", "truncated"}})
    observed.update({key: value for key, value in capture.items() if key != "file_projection"})
    public_field = {"Stop": "last_assistant_message", "UserPromptSubmit": "prompt",
                    "PublicMessageSegment": "text"}.get(event["type"])
    public_text = observed.get(public_field, observed.get("message", "") if event["type"] == "Stop" else "")
    if (event["type"] not in {"PreToolUse", "PostToolUse", "Stop", "UserPromptSubmit", "PublicMessageSegment"}
            or public_field and (not isinstance(public_text, str) or not public_text.strip())):
        complete(runtime, project, event_id)
        return {"status": "not_applicable", "indexed": False, "reindexed": False}
    if not runtime.config["work_memory"]["enabled"]:
        # A normal short Stop already retains its available public evidence in
        # events. Optional work history must not become a prerequisite to seal
        # that stage. Existing repair jobs and a longer frozen public capture
        # still need recovery before their stage can consume the original Stop.
        if (event["type"] == "Stop" and not job
                and observed_public("Stop", payload, require_complete=True)
                and observed_public("Stop", observed, require_complete=True)
                and public_text == payload.get("last_assistant_message")):
            return {"status": "not_applicable", "reason": "public_evidence_preserved",
                    "indexed": False, "reindexed": False}
        return {"status": "deferred", "reason": "work_memory_disabled", "indexed": False, "reindexed": False}
    projection = capture.get("file_projection")
    if projection is None:
        source_workspace = payload.get("cwd", payload.get("workspace"))
        if not job and source_workspace:
            if not isinstance(source_workspace, str) or checkout_key(source_workspace) != key:
                raise ContractError("work recovery checkout changed")
            workspace = source_workspace
        projection = legacy_projection(runtime, project, event, workspace, raw=observed,
                                       infer_targets=bool(job or source_workspace))
    projection_links(event, checkout_key(workspace), projection)
    result = runtime._work_capture_event(project, event_id, workspace, raw=observed, _file_projection=projection)
    complete(runtime, project, event_id)
    return dict(result, status="completed") if result is not None else {
        "status": "not_applicable", "indexed": False, "reindexed": False}


def recover(runtime, project, *, exclude_event=None, event_id=None, limit=2):
    """Writer-only bounded repair. It indexes original evidence, granting no authority."""
    from .runtime import ContractError
    if not runtime.config["work_memory"]["enabled"]:
        return 0
    if not runtime.db.in_transaction:
        raise ContractError("work recovery requires an existing write transaction")
    rows = runtime.db.execute("SELECT * FROM work_capture_pending WHERE project=? AND next_try<=? "
        "AND (? IS NULL OR event_id!=?) AND (? IS NULL OR event_id=?) ORDER BY next_try,created,event_id LIMIT ?",
        (project, time.time(), exclude_event, exclude_event, event_id, event_id, limit)).fetchall()
    repaired = 0
    for job in rows:
        runtime.db.execute("SAVEPOINT work_projection_retry")
        try:
            result = restore(runtime, project, job["event_id"], job["workspace"])
        except (OSError, ValueError, TypeError, sqlite3.Error, ContractError) as exc:
            runtime.db.execute("ROLLBACK TO work_projection_retry")
            runtime.db.execute("RELEASE work_projection_retry")
            failed(runtime, project, job["event_id"], exc)
        else:
            runtime.db.execute("RELEASE work_projection_retry")
            repaired += result["status"] == "completed"
    return repaired
