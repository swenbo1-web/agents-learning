"""Bounded current-task recovery after repeated context compaction."""
from __future__ import annotations

import json
import math
import re
import sqlite3
import time

from .work_files import checkout_key


_STATUS = re.compile(r"进度|进展|完成度|\b(?:progress|status)\b", re.I)
_AS_OF = re.compile(r"截至|截止到|\bas of\b", re.I)


def recovery_stage(goal):
    """A request for a status report can legitimately need older reports."""
    from .automatic_relevance import single_stage
    stage = single_stage(goal)
    return stage[0] if stage and not _STATUS.search(goal) else None


def earlier_snapshot(body, current):
    """Identify an explicitly dated progress heading, never infer age from rank."""
    from .automatic_relevance import reusable_guidance, single_stage
    from .work_handoff import carries_handoff_details
    if (body.get("type") != "public_summary" or body.get("validation_level") != "reported"
            or body.get("completion", "complete") != "complete"):
        return None
    title, text = body["title"], body["summary"]
    lead = text[:180]
    anchor = _AS_OF.search(lead)
    if not anchor or not _STATUS.search(lead.partition("\n")[0]) or not single_stage(lead[anchor.end():]):
        return None
    if carries_handoff_details(text) or reusable_guidance(title, text):
        return None
    stage = single_stage(text)
    if stage and stage[0] < current - 1:
        return stage[0]
    return None


def prior_references(runtime, project, conversation, task, workspace, previous, environment):
    """Only complete reported facts from the preceding context can anchor a recovery."""
    from .context_dedup import POLICY_VERSION, scope_key
    if not workspace or previous["epoch"] < 1:
        return {}
    scope = scope_key(runtime, conversation, None, workspace, task, previous["epoch"], environment)
    try:
        injected = json.loads(previous["injected"])
        if not isinstance(injected, list) or not 1 <= len(injected) <= 3:
            return {}
        rows = runtime.db.execute(
            "SELECT item_id,revision,source_version,material_key,text_key,created FROM context_delivery_cache "
            "WHERE project=? AND scope=? AND policy=? AND channel='formal' AND conversation=? AND agent='' "
            "LIMIT 4", (project, scope, POLICY_VERSION, conversation)).fetchall()
        # The cache may be trimmed independently. A surviving subset
        # must not make a different selection look like the previous set.
        if len(rows) != len(injected) or {f"{row[0]}@{row[1]}" for row in rows} != set(injected):
            return {}
        # A spare task-focus title is neither a complete fact nor a missing
        # receipt. Exclude only that exact, demonstrably index-only entry,
        # after checking the complete set of cached delivery identities.
        if len(rows) > 1 and any(not row[4] for row in rows):
            refs = json.loads(previous["retrieval_refs"])
            extra = [(ref.get("knowledge_id"), str(ref.get("revision"))) for ref in refs
                     if isinstance(ref, dict) and ref.get("match") == {"task_focus": True}]
            if len(extra) == 1:
                rows = [r for r in rows if not (tuple(r[:2]) == extra[0] and not r[4]
                                               and isinstance(r[3], str) and r[3].endswith(":[]"))]
        now = time.time()
        if any(not row[4] or type(row[5]) not in (int, float) or not 0 < row[5] <= now for row in rows):
            return {}
        return {tuple(row[:5]): row[5] for row in rows}
    except (sqlite3.Error, ValueError, TypeError):
        return {}  # A missing optional cache cannot invalidate ordinary retrieval.


def repeated_reference(previous, entry, card):
    # The formal text key requires complete content, conditions and metadata.
    # Equal IDs alone cannot establish unchanged evidence or displayed text.
    return bool(previous and entry and entry.get("text_key") and not card.get("read_required")
                and not card.get("source_caveat") and not card.get("problem_changed")
                and card.get("source_health") == "valid"
                and tuple(entry[k] for k in ("item_id", "revision", "source_version", "material_key", "text_key"))
                in previous)


def repeated_background(previous, item, body, task, epoch, *, first):
    from .work_handoff import carries_handoff_details
    from .work_memory import _same_exposure_task, _work_file_risk
    # The leading record anchors freshness to the immediately preceding
    # context. An index displaced by a newer edit must keep its *actual*
    # earlier receipt instead of being marked as shown at every compaction.
    seen = previous["context_epoch"]
    if (type(epoch) is not int or epoch <= 1 or type(seen) is not int or not 0 < seen < epoch
            or (first and seen != epoch - 1)):
        return False
    if not first and any(carries_handoff_details(body.get(key, "")) for key in ("title", "summary")):
        return False
    return (not item.get("pending_counterexample_count") and not item.get("_source_risk_kind")
            and previous["method"] == "hook" and previous["delivery"] == "persistent"
            and previous["source_version"] == item["source_version"] and previous["revision"] == item["revision"]
            and _same_exposure_task(previous["task_key"], task) and not _work_file_risk(item))


def _usable(item, owner):
    from .work_memory import _work_file_risk, _work_source_recheck
    files = item.get("files", ())
    return (item.get("type") == "file_change" and item.get("task_binding_known") is True
            and item.get("automatic_eligible", True) and item.get("source_version")
            and item.get("state") == "unknown" and item.get("validation_level") == "tool_observed"
            and item.get("completion") == "complete" and not item.get("file_projection_incomplete")
            and not item.get("file_state_changed") and not item.get("source_changed")
            and not item.get("_source_risk_kind") and not item.get("pending_counterexample_count")
            and not _work_source_recheck(item) and not _work_file_risk(item)
            and item.get("files_count") == len(files) == 1 and files[0].get("checkout_key") == owner
            and files[0].get("relation") == "write_target"
            and files[0].get("current_version", {}).get("status") == "stat_observed"
            and files[0].get("version_changed") is False)


def recent_write(runtime, project, conversation, task, workspace, items, excluded, *, references=None):
    """Bound the read by conversation *before* testing task and file eligibility."""
    from .runtime import digest
    if not workspace or any(i.get("reference_role") == "task_handoff" for i in items):
        return None
    if len(items) >= 2:
        times = [item.get("_previous_background_at") for item in items[:2]]
    elif not items and references:
        times = references.values()
    else:
        return None
    if not all(type(t) in (int, float) and math.isfinite(t) and t > 0 for t in times):
        return None
    owner = checkout_key(workspace)
    rows = runtime.db.execute(
        "SELECT id,event_id,revision,source_hash,created,workspace_key,task_id,task_revision,agent,body "
        "FROM work_memories WHERE project=? AND conversation=? AND created>? AND created<=? "
        "ORDER BY created DESC LIMIT 12", (project, conversation, max(times), time.time()))
    for row in rows:
        if (not row["event_id"] or row["event_id"] == excluded or row["agent"] is not None
                or row["workspace_key"] != owner or row["task_id"] != task["id"]
                or row["task_revision"] != task["revision"]):
            continue
        if not isinstance(row["body"], str):
            return None
        body = json.loads(row["body"])
        if not isinstance(body, dict):
            return None
        if body.get("type") != "file_change" or body.get("assignment_id") is not None:
            continue
        # Never walk back to an older edit when the latest one cannot be verified.
        if (any(i["memory_id"] == row["id"] for i in items)
                or not isinstance(body.get("coverage", {}), dict)
                or body.get("validation_level") != "tool_observed"):
            return None
        # Freeze the captured file identity here. Only the final transaction
        # needs to load the live file, evidence graph and publication state.
        links = runtime.db.execute(
            "SELECT relative_path,version,checkout_key,relation FROM work_file_links "
            "WHERE project=? AND event_id=? LIMIT 2", (project, row["event_id"])).fetchall()
        if len(links) != 1 or links[0]["checkout_key"] != owner or links[0]["relation"] != "write_target":
            return None
        return {"memory_id": row["id"], "revision": row["revision"], "created": row["created"],
                "event_id": row["event_id"], "source_hash": row["source_hash"], "body_hash": digest(row["body"]),
                "path": links[0]["relative_path"], "version": json.loads(links[0]["version"])}
    return None


def recovery_index(runtime, project, conversation, task, proposal, workspace, query, notices):
    """Revalidate at assembly. Never quote tool output or turn a write into a result."""
    from .runtime import ContractError, digest
    owner = checkout_key(workspace)
    try:
        # A source digest alone does not establish who owns the event.
        row = runtime.db.execute(
            "SELECT m.body FROM work_memories m JOIN events e ON e.project=m.project AND e.id=m.event_id "
            "WHERE m.project=? AND m.id=? AND m.conversation=? AND m.workspace_key=? "
            "AND m.task_id=? AND m.task_revision=? AND m.agent IS NULL AND m.created=? "
            "AND m.event_id=? AND m.source_hash=? AND e.capture_digest=m.source_hash "
            "AND e.conversation=m.conversation AND e.task_id=m.task_id AND e.task_revision=m.task_revision "
            "AND e.agent IS NULL AND e.assignment_id IS NULL AND e.type='PostToolUse' AND e.created=m.created",
            (project, proposal["memory_id"], conversation, owner, task["id"], task["revision"],
             proposal["created"], proposal["event_id"], proposal["source_hash"])).fetchone()
        if row is None or digest(row["body"]) != proposal["body_hash"]:
            return None
        checked = runtime.work_validate_items(project, [proposal], workspace=workspace,
                                              applicability_query=query, _notice_gate=notices)
    except ContractError:
        raise
    except (sqlite3.Error, OSError, ValueError, TypeError, KeyError):
        return None  # An optional replacement must not take the original index down with it.
    if not checked or not _usable(checked[0], owner):
        return None
    current = checked[0]
    file = current["files"][0]
    if (current["source_event_refs"] != [proposal["event_id"]] or file["relative_path"] != proposal["path"]
            or file["version"] != proposal["version"]):
        return None
    card = {k: current[k] for k in ("memory_id", "revision", "state", "validation_level")}
    card.update(title="本任务写入目标，结果待核实", read_required=True,
                files=[{"path": file["relative_path"]}])
    coverage = current.get("coverage", {})
    if coverage.get("truncated") or coverage.get("full_original_available") is False:
        card["source_coverage"] = "partial"
    elif coverage.get("full_original_available") is not True:
        card["source_coverage"] = "unknown"
    return current, card
