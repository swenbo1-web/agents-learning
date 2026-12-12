"""Project-scoped, compressed SQLite evidence archives for offline recovery."""
from __future__ import annotations

from contextlib import closing, nullcontext
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import time
import uuid
import zlib

from .context_handle_redaction import has_context_handle_text, redact_context_handle_text
from .host_sessions import host_scope_key
from .runtime import ContractError, clean, encode
from .storage_archive_corrections import affected_archive_rows, correction_projection
from .storage_compression import compression_for, compression_reader, compression_writer
from .runtime_storage import STORAGE_SCHEMA
from .storage_paths import require_no_sqlite_companions
from .tool_event_input import SOURCE_FIELD, logical_payload
from .workspace_links import open_workspace_link_view, workspace_project


FORMAT = "agent-learning-project-archive-v2"
_ARCHIVE_VERSIONS = {"agent-learning-project-archive-v1": 1, FORMAT: 2}
_APPLICATION_ID = 0x414C5041
_SOURCE_SCHEMAS = frozenset({25, 26, STORAGE_SCHEMA})
_MAX_HEADER = 32768
_MAX_DATABASE = 8 * 1024 ** 3
_CHUNK = 1024 * 1024
_BATCH = 128

# Explicit columns keep runtime settings, permissions, handles and leases out
# of the portable format, including future columns added to current tables.
_TABLE_COLUMNS = {
    "events": "project id conversation task_id task_revision agent operation type outcome payload created "
              "task_write_version execution_epoch assignment_id task_status capture_digest tool_input_digest business_digest",
    "operations": "project id conversation task_id task_revision agent state last_event task_write_version "
                  "execution_epoch assignment_id decision observation conflict tool_name host_epoch",
    "tasks": "project id conversation revision goal status updated write_version execution_epoch",
    "task_snapshots": "project id revision conversation goal status updated",
    "task_states": "project id revision write_version conversation status execution_epoch updated",
    "deliveries": "project task_id revision problem_id",
    "delivery_rounds": "project task_id revision write_version problem_id event_id created",
    "work_memories": "project id event_id revision body source_hash workspace_key conversation task_id task_revision agent created",
    "work_memory_sources": "project memory_id event_id source_hash source_version",
    "work_file_links": "project event_id checkout_key relative_path path_key relation version",
    "knowledge": "project id revision body created",
    "active": "project id revision",
    "knowledge_sources": "project knowledge_id revision candidate_id problem_id problem_revision evidence_refs created",
    "knowledge_actions": "project request_id input_digest input action knowledge_id revision actor reason evidence_refs "
                         "before_state after_state response created",
    "knowledge_feedback": "project knowledge_id revision problem_id kind created disposition disposition_reason disposition_receipt",
    "candidates": "project id problem problem_revision body status created",
    "problems": "project id conversation task_id task_revision revision summary category status knowledge_id "
                "knowledge_revision resolution_status created",
    "problem_events": "project problem event role",
    "review_phases": "project id host_scope conversation task_id task_revision delivery_version start_time "
                     "session_epoch governance_epoch state event_id created omitted_sources",
    "history_materials": "project id source_key content_hash body created",
    "history_units": "project id material_id unit_index body problem_id",
    "candidate_reference_lineage": "project event_id candidate_id reference_version relation created",
}
_V1_TABLES = {name: tuple(columns.split()) for name, columns in _TABLE_COLUMNS.items()}
_ARCHIVE_TABLES = {1: _V1_TABLES, 2: {**_V1_TABLES, "candidate_reference_feedback": (
    "project", "candidate_id", "reference_version", "problem_id", "state", "summary", "created")}}
_META = "CREATE TABLE archive_manifest (metadata TEXT NOT NULL)"
_JSON_FIELDS = frozenset({"payload", "body", "before_state", "after_state", "input", "response",
                          "disposition_receipt", "evidence_refs", "omitted_sources"})
_TEXT_FIELDS = frozenset({"goal", "summary", "reason", "actor", "disposition_reason"})
_HANDLE_TOKEN = re.compile(r"(?i)(?<![0-9a-f])[0-9a-f]{32}(?![0-9a-f])")
_CLIP_MARKER = "...[truncated]..."
_PRIVATE_KEYS = frozenset({
    "contextaccess", "contexthandle", "parentcontexthandle", "trajectorytoken", "capability", "panelcapability",
    "alpcontexthandle", "alpparentcontexthandle",
    "approvalpolicy", "permissionscoperoots", "executionrules", "executionpolicy", "executionpolicies",
    "assignmentpermissions", "assignmentscope", "modelsettings", "modelconfig", "providerconfig",
    "adminsettings", "adminpolicy", "personalconfig", "hostsettings", "executorconfig", "leasedetails",
})
_PRIVATE_EVENTS = {
    "TaskUpdate": ("goal", "status", "write_version", "execution_epoch"),
    "ExecutionApproval": ("write_version", "execution_epoch"),
    "ExecutionFence": ("reason", "status", "execution_epoch"),
}
_PRIVATE_TOOL_NAMES = (r"(?:task_update|session_context|learning_status|learning_panel(?:_direct)?_action|"
                       r"learning_panel_open|admin_settings|execution_approval)")
_PRIVATE_TOOL = re.compile(r"(?P<namespace>mcp__(?:agent_learning|agent-learning|agent-learning_agent_learning)__|"
                           r"(?:agent_learning|agent-learning_agent_learning)_)?" + _PRIVATE_TOOL_NAMES)
_NORMALIZED_PRIVATE_TOOL = re.compile(r"(?:^|_)" + _PRIVATE_TOOL_NAMES + r"\Z")
_MCP_TOOL_WRAPPERS = frozenset({"call_mcp_tool", "mcpserver/tool/call"})
_ALP_SERVERS = frozenset({"agent_learning", "agent-learning", "agent-learning_agent_learning"})
_TOOL_RESULT_FIELDS = ("exit_code", "exitCode", "isError", "is_error", "success")
_HEX = re.compile(r"[a-f0-9]{64}\Z")
_IDENTITY = re.compile(r"[a-f0-9]{32}\Z")


def _archive_ddl(name, columns):
    definitions = ", ".join("project TEXT NOT NULL" if c == "project" else c for c in columns)
    return f"CREATE TABLE archive_{name} (archive_sequence INTEGER PRIMARY KEY, redacted INTEGER NOT NULL, {definitions})"


def _archive_schema(version):
    return {"archive_manifest": _META, **{
        f"archive_{name}": _archive_ddl(name, columns) for name, columns in _ARCHIVE_TABLES[version].items()
    }}


def _new_path(value):
    path = Path(value).expanduser().absolute()
    if path.name.casefold().startswith("runtime.sqlite3"):
        raise ContractError("an evidence archive cannot target a runtime database")
    parent = path.parent.resolve(strict=True)
    if not parent.is_dir():
        raise ContractError("archive destination must have an existing directory")
    path = parent / path.name
    if path.exists() or path.is_symlink():
        raise ContractError("archive destination must be a new file")
    return path


def _source_path(value):
    path = Path(value).expanduser().resolve(strict=True)
    if not path.is_file():
        raise ContractError("archive source must be an existing file")
    return path


def _publish(path, target):
    # An exclusive hard link is atomic and cannot replace an intervening
    # destination on either POSIX or Windows.
    if os.name != "nt":
        path.chmod(0o600)
    try:
        os.link(path, target)
    except FileExistsError as exc:
        raise ContractError("archive destination already exists") from exc


def _archive_text(text, known_handles=()):
    text = redact_context_handle_text(text, known_handles=known_handles)
    if _CLIP_MARKER in text:
        # Evidence clipping can retain the whole value while losing its label.
        # Redact complete handle-shaped values only in those partial fragments.
        return _HANDLE_TOKEN.sub("[REDACTED]", text)
    return text


def _mask_private(value, known_handles=()):
    if isinstance(value, dict):
        return {key: "[REDACTED]" if re.sub(r"[^a-z]", "", key.casefold()) in _PRIVATE_KEYS
                else _mask_private(item, known_handles)
                for key, item in value.items()}
    if isinstance(value, list):
        return [_mask_private(item, known_handles) for item in value]
    if isinstance(value, str):
        return _archive_text(value, known_handles)
    return value


def _wrapper_field(arguments, keys):
    return {arguments[key].casefold() if isinstance(arguments[key], str) else None
            for key in keys if key in arguments}


def _private_tool(tool_name, arguments):
    if not isinstance(tool_name, str):
        return False
    name = tool_name.casefold()
    if _PRIVATE_TOOL.fullmatch(name):
        return True
    if name not in _MCP_TOOL_WRAPPERS or not isinstance(arguments, dict):
        return False
    names = _wrapper_field(arguments, ("tool_name", "toolName", "tool"))
    servers = _wrapper_field(arguments, ("server_name", "serverName", "server"))
    if len(names) != 1 or None in names or len(servers) > 1:
        return False
    match = _PRIVATE_TOOL.fullmatch(next(iter(names)))
    return bool(match and (servers <= _ALP_SERVERS if servers else match.group("namespace")))


def _project_tool_evidence(payload):
    if not isinstance(payload, dict):
        return
    native = payload.get("toolCall")
    native_private = isinstance(native, dict) and _private_tool(native.get("name"), native.get("args"))
    tool_name = payload.get("tool_name")
    # Already-normalized history used the suffix matcher before native archive
    # support. Keep that protection for unknown older host prefixes.
    normalized_private = isinstance(tool_name, str) and _NORMALIZED_PRIVATE_TOOL.search(tool_name.casefold())
    if not native_private and not normalized_private and not _private_tool(tool_name, payload.get("tool_input")):
        return
    if native_private:
        payload["toolCall"] = {"name": native["name"]}
    payload.pop("tool_input", None)
    error = payload.pop("error", None)
    if isinstance(error, str):
        payload["isError"] = bool(error)
    if "tool_response" in payload:
        response = payload["tool_response"]
        payload["tool_response"] = {key: response[key] for key in _TOOL_RESULT_FIELDS
                                    if isinstance(response, dict) and type(response.get(key)) in (int, bool)}


def _archived_value(column, value, event_kind=None, *, known_handles=()):
    if not isinstance(value, str):
        return value
    if column in _JSON_FIELDS:
        event_fields = _PRIVATE_EVENTS.get(event_kind) if column == "payload" else None
        try:
            parsed = json.loads(value)
        except (ValueError, OverflowError, RecursionError):
            return "{}" if event_fields else _mask_private(clean(value), known_handles)
        projected = _mask_private(clean(parsed), known_handles)
        if event_fields:
            projected = {key: projected[key] for key in event_fields
                         if isinstance(projected, dict) and type(projected.get(key)) in (str, int, bool)}
        elif column == "payload" and event_kind:
            _project_tool_evidence(projected)
        return value if parsed == projected else encode(projected)
    return _mask_private(clean(value), known_handles) if column in _TEXT_FIELDS else value


def _records(db, project, table, columns):
    fields = ", ".join("source." + column for column in columns)
    if table == "problem_events":
        fields = "problem.project, " + ", ".join("source." + c for c in columns if c != "project")
        return db.execute(
            "SELECT source.rowid, " + fields + " FROM problem_events source "
            "JOIN problems problem ON problem.id=source.problem "
            "JOIN events event ON event.id=source.event AND event.project=problem.project "
            "WHERE problem.project=?", (project,),
        )
    # Join historical bridge rows on both reference and owning project.
    filters = {
        "work_memory_sources": " AND EXISTS (SELECT 1 FROM work_memories item "
                               "WHERE item.project=source.project AND item.id=source.memory_id) "
                               "AND EXISTS (SELECT 1 FROM events event "
                               "WHERE event.project=source.project AND event.id=source.event_id)",
        "history_units": " AND EXISTS (SELECT 1 FROM history_materials item "
                         "WHERE item.project=source.project AND item.id=source.material_id)",
        "candidate_reference_lineage": " AND EXISTS (SELECT 1 FROM events event "
                                       "WHERE event.project=source.project AND event.id=source.event_id) "
                                       "AND EXISTS (SELECT 1 FROM candidates item "
                                       "WHERE item.project=source.project AND item.id=source.candidate_id)",
        "candidate_reference_feedback": " AND EXISTS (SELECT 1 FROM candidates item "
                                        "WHERE item.project=source.project AND item.id=source.candidate_id) "
                                        "AND EXISTS (SELECT 1 FROM problems item "
                                        "WHERE item.project=source.project AND item.id=source.problem_id)",
    }
    index = " INDEXED BY events_scope" if table == "events" else ""
    return db.execute(f"SELECT source.rowid, {fields} FROM {table} source{index} "
                      f"WHERE source.project=?{filters.get(table, '')}", (project,))


def _snapshot(home, workspace, path, host, host_instance):
    if not workspace or not Path(workspace).is_absolute() or not Path(workspace).is_dir():
        raise ContractError("project archive requires an explicit absolute workspace directory")
    host_scope_key(host, host_instance)
    with open_workspace_link_view(home, host=host, host_instance=host_instance) as source:
        source.db.execute("BEGIN")
        project = workspace_project(source, workspace)
        version = source.db.execute("PRAGMA user_version").fetchone()[0]
        if version not in _SOURCE_SCHEMAS:
            raise ContractError("project archive requires database schema 25 or newer supported schema")
        known_handles = {handle.lower() for (handle,) in source.db.execute(
            "SELECT handle FROM context_access WHERE project=? UNION ALL "
            "SELECT context_handle FROM assignments WHERE project=?", (project, project))
            if isinstance(handle, str) and _HANDLE_TOKEN.fullmatch(handle)}
        corrections = affected_archive_rows(source.db, project)
        metadata = {"format": FORMAT, "archive_id": uuid.uuid4().hex, "project_id": project,
                    "source_schema": version, "created": time.time(), "read_only_evidence": True,
                    "counts": {}, "redacted_rows": 0}
        archive_version = _ARCHIVE_VERSIONS[FORMAT]
        with closing(sqlite3.connect(path)) as archive:
            archive.execute(f"PRAGMA application_id={_APPLICATION_ID}")
            archive.execute(f"PRAGMA user_version={archive_version}")
            page_size = archive.execute("PRAGMA page_size").fetchone()[0]
            archive.execute("BEGIN")
            for statement in _archive_schema(archive_version).values():
                archive.execute(statement)
            for table, columns in _ARCHIVE_TABLES[archive_version].items():
                cursor = _records(source.db, project, table, columns)
                placeholders = ",".join("?" for _ in range(len(columns) + 2))
                statement = f"INSERT INTO archive_{table} VALUES({placeholders})"
                event_index = columns.index("type") if table == "events" else None
                if event_index is not None:
                    event_id_index, payload_index = columns.index("id"), columns.index("payload")
                count = 0
                while batch := cursor.fetchmany(_BATCH):
                    converted = []
                    for sequence, *original in batch:
                        event_kind = original[event_index] if event_index is not None else None
                        masked = correction_projection(table, dict(zip(columns, original)), corrections) if corrections else {}
                        if event_kind == "PostToolUse" and "payload" not in masked:
                            original[payload_index] = logical_payload(
                                source.db, project, original[event_id_index], original[payload_index], strict=True)
                        values = [masked[column] if column in masked else
                                  _archived_value(column, value, event_kind, known_handles=known_handles)
                                  for column, value in zip(columns, original)]
                        redacted = values != original
                        metadata["redacted_rows"] += int(redacted)
                        converted.append((sequence, int(redacted), *values))
                    archive.executemany(statement, converted)
                    count += len(batch)
                    if archive.execute("PRAGMA page_count").fetchone()[0] * page_size > _MAX_DATABASE:
                        raise ContractError("project archive exceeded the supported size")
                metadata["counts"][table] = count
            archive.execute("INSERT INTO archive_manifest VALUES(?)", (encode(metadata),))
            archive.commit()
    return metadata


def _metadata_ok(data):
    if not isinstance(data, dict) or not isinstance(data.get("format"), str):
        return False
    version = _ARCHIVE_VERSIONS.get(data["format"])
    return (
        version is not None and
        set(data) == {"format", "archive_id", "project_id", "source_schema", "created",
                      "read_only_evidence", "counts", "redacted_rows"} and
        data["read_only_evidence"] is True and
        type(data["source_schema"]) is int and data["source_schema"] in _SOURCE_SCHEMAS and
        isinstance(data["archive_id"], str) and bool(_IDENTITY.fullmatch(data["archive_id"])) and
        isinstance(data["project_id"], str) and 1 <= len(data["project_id"]) <= 512 and
        type(data["created"]) in (int, float) and 0 <= data["created"] <= 10 ** 12 and
        isinstance(data["counts"], dict) and set(data["counts"]) == _ARCHIVE_TABLES[version].keys() and
        all(type(count) is int and 0 <= count <= _MAX_DATABASE for count in data["counts"].values()) and
        type(data["redacted_rows"]) is int and 0 <= data["redacted_rows"] <= sum(data["counts"].values())
    )


def _exposed_handle(column, value):
    if not isinstance(value, str):
        return False
    if _CLIP_MARKER not in value:
        return has_context_handle_text(value)
    if column in _JSON_FIELDS:
        try:
            decoded = json.loads(value)
        except (ValueError, OverflowError, RecursionError):
            pass
        else:
            return _mask_private(decoded) != decoded
    return _archive_text(value) != value


def _check_private_projection(db, version):
    handle_error = "project archive contains an exposed context handle; export it again before sharing"
    for table, columns in _ARCHIVE_TABLES[version].items():
        if table == "events":
            continue  # The event audit below also checks structured private calls.
        fields = [column for column in columns if column in _JSON_FIELDS or column in _TEXT_FIELDS]
        if not fields:
            continue
        # instr checks beyond embedded NULs. LIKE stops at the first NUL.
        prefilter = " OR ".join(f"instr(lower({column}), 'handle') OR instr({column}, ?)" for column in fields)
        query = f"SELECT {', '.join(fields)} FROM archive_{table} WHERE {prefilter}"
        with closing(db.execute(query, (_CLIP_MARKER,) * len(fields))) as rows:
            for row in rows:
                if any(_exposed_handle(column, value) for column, value in zip(fields, row)):
                    raise ContractError(handle_error)

    # Audit known structured private event forms and named handles in output.
    placeholders = ",".join("?" for _ in _PRIVATE_EVENTS)
    query = (f"SELECT type,payload FROM archive_events WHERE type IN ({placeholders}) "
             "OR instr(payload, '\"tool_name\"') OR instr(payload, '\"toolCall\"') "
             "OR instr(lower(payload), 'handle') OR instr(payload, ?) "
             "OR (type='PostToolUse' AND instr(payload, ?))")
    # Finalize the statement even when the first row is rejected. Otherwise
    # Windows can retain a lock on the temporary SQLite file during cleanup.
    with closing(db.execute(query, (*_PRIVATE_EVENTS, _CLIP_MARKER, encode(SOURCE_FIELD)))) as rows:
        for event_kind, payload in rows:
            if _exposed_handle("payload", payload):
                raise ContractError(handle_error)
            if event_kind in _PRIVATE_EVENTS:
                projected = _archived_value("payload", payload, event_kind) if isinstance(payload, str) else "{}"
                matches = projected == payload
            else:
                try:
                    original = json.loads(payload)
                except (ValueError, OverflowError, RecursionError, TypeError):
                    continue
                if not isinstance(original, dict):
                    continue
                if event_kind == "PostToolUse" and SOURCE_FIELD in original:
                    raise ContractError("project archive contains an unresolved tool input reference; export it again before sharing")
                projected = original.copy()
                _project_tool_evidence(projected)
                matches = projected == original
            if not matches:
                raise ContractError("project archive contains unprojected private tool evidence; export it again before sharing")


def _check_sqlite(path, metadata, *, require_private_projection=False):
    version = _ARCHIVE_VERSIONS[metadata["format"]]
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True, timeout=1)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        if (db.execute("PRAGMA application_id").fetchone()[0] != _APPLICATION_ID or
                db.execute("PRAGMA user_version").fetchone()[0] != version or
                dict(db.execute("SELECT name,sql FROM sqlite_schema")) != _archive_schema(version) or
                db.execute("SELECT metadata FROM archive_manifest LIMIT 2").fetchall() != [(encode(metadata),)] or
                db.execute("PRAGMA quick_check(1)").fetchall() != [("ok",)]):
            raise ContractError("project archive SQLite structure did not verify")
        redacted = 0
        for table, expected in metadata["counts"].items():
            count, invalid, masked = db.execute(
                f"SELECT COUNT(*), COALESCE(SUM(project IS NOT ? OR redacted NOT IN (0,1)),0), "
                f"COALESCE(SUM(redacted),0) FROM archive_{table}", (metadata["project_id"],),
            ).fetchone()
            if count != expected or invalid:
                raise ContractError("project archive contained invalid scope or counts")
            redacted += masked
        if redacted != metadata["redacted_rows"]:
            raise ContractError("project archive redaction counts did not verify")
        if metadata["counts"].get("candidate_reference_feedback"):
            query = ("SELECT 1 FROM archive_candidate_reference_feedback f "
                     "LEFT JOIN archive_candidates c ON c.project=f.project AND c.id=f.candidate_id "
                     "LEFT JOIN archive_problems p ON p.project=f.project AND p.id=f.problem_id "
                     "WHERE c.id IS NULL OR p.id IS NULL OR f.state IS NULL OR f.state NOT IN ('resolved','unresolved') "
                     "OR typeof(f.reference_version) <> 'text' OR length(f.reference_version) <> 64 "
                     "OR length(CAST(f.reference_version AS BLOB)) <> 64 "
                     "OR f.reference_version GLOB '*[^0-9a-f]*' OR typeof(f.summary) <> 'text' "
                     "OR typeof(f.created) NOT IN ('integer','real') OR f.created NOT BETWEEN 0 AND 1e12 LIMIT 1")
            with closing(db.execute(query)) as invalid_feedback:
                if invalid_feedback.fetchone():
                    raise ContractError("project archive contains invalid candidate feedback links, version, state, or time")
            duplicate_query = ("SELECT 1 FROM archive_candidate_reference_feedback "
                               "GROUP BY project,candidate_id,reference_version,problem_id HAVING COUNT(*) > 1 LIMIT 1")
            with closing(db.execute(duplicate_query)) as duplicate_feedback:
                if duplicate_feedback.fetchone():
                    raise ContractError("project archive contains duplicate candidate feedback keys")
        if require_private_projection:
            _check_private_projection(db, version)
            corrections = affected_archive_rows(db, metadata["project_id"], archive=True)
            if corrections:
                _check_correction_projection(db, version, corrections)


def _check_correction_projection(db, version, corrections):
    linked = {
        "candidate_reference_feedback": ("candidates", "problems"),
        "knowledge_actions": ("events", "knowledge"), "knowledge_feedback": ("knowledge", "problems"),
        "work_file_links": ("events",),
    }
    for table, columns in _ARCHIVE_TABLES[version].items():
        if table not in corrections and not any(name in corrections for name in linked.get(table, ())):
            continue
        with closing(db.execute(f"SELECT {', '.join(columns)} FROM archive_{table}")) as rows:
            for values in rows:
                record = dict(zip(columns, values))
                expected = correction_projection(table, record, corrections)
                if any(record[field] != value for field, value in expected.items()):
                    raise ContractError("project archive contains invalidated evidence; export it again before sharing")


def _checksum(path):
    check = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(_CHUNK):
            check.update(block)
    return check.hexdigest()


def _unpack(source, target=None, *, require_private_projection=False):
    try:
        with compression_reader(source) as archive:
            header = archive.readline(_MAX_HEADER + 1)
            if len(header) > _MAX_HEADER or not header.endswith(b"\n"):
                raise ContractError("project archive has an invalid manifest")
            document = json.loads(header)
            if not isinstance(document, dict) or set(document) != {"metadata", "database_bytes", "sha256"}:
                raise ContractError("project archive has an invalid manifest")
            metadata, size, expected = document["metadata"], document["database_bytes"], document["sha256"]
            if (not _metadata_ok(metadata) or type(size) is not int or not 1 <= size <= _MAX_DATABASE or
                    not isinstance(expected, str) or not _HEX.fullmatch(expected)):
                raise ContractError("project archive has an invalid manifest")
            check = hashlib.sha256()
            with (target.open("xb") if target is not None else nullcontext()) as out:
                remaining = size
                while remaining:
                    data = archive.read(min(_CHUNK, remaining))
                    if not data:
                        raise ContractError("project archive is incomplete")
                    remaining -= len(data)
                    check.update(data)
                    if out is not None:
                        out.write(data)
                if archive.read(1) or check.hexdigest() != expected:
                    raise ContractError("project archive checksum did not verify")
                if out is not None:
                    out.flush()
                    os.fsync(out.fileno())
        if target is not None:
            _check_sqlite(target, metadata, require_private_projection=require_private_projection)
    except ContractError:
        raise
    except (OSError, EOFError, ValueError, sqlite3.Error, zlib.error, RecursionError) as exc:
        raise ContractError("project archive could not be verified") from exc
    return {**metadata, "database_bytes": size, "sha256": expected}


def export_project_archive(home, workspace, destination, *, host="codex", host_instance="default"):
    """Export selected evidence without creating or modifying a live Runtime."""
    target = _new_path(destination)
    codec = compression_for(target)
    try:
        with tempfile.TemporaryDirectory(prefix=".alp-project-", dir=target.parent) as directory:
            staging = Path(directory)
            database = staging / "evidence.sqlite3"
            metadata = _snapshot(home, workspace, database, host, host_instance)
            size = database.stat().st_size
            if not 1 <= size <= _MAX_DATABASE or not _metadata_ok(metadata):
                raise ContractError("project archive exceeded the supported format")
            _check_sqlite(database, metadata)
            checksum = _checksum(database)
            header = encode({"metadata": metadata, "database_bytes": size, "sha256": checksum}).encode("utf-8")
            if len(header) + 1 > _MAX_HEADER:
                raise ContractError("project archive manifest exceeded the supported size")
            staged = staging / "archive.compressed"
            with staged.open("xb") as out, database.open("rb") as records:
                with compression_writer(out, codec) as compressed:
                    compressed.write(header + b"\n")
                    while data := records.read(_CHUNK):
                        compressed.write(data)
                out.flush()
                os.fsync(out.fileno())
            verified = _unpack(staged)
            if verified["sha256"] != checksum or verified["archive_id"] != metadata["archive_id"]:
                raise ContractError("project archive round-trip identity changed")
            archive_bytes = staged.stat().st_size
            _publish(staged, target)
    except ContractError:
        raise
    except (OSError, sqlite3.Error, ValueError, RecursionError) as exc:
        raise ContractError("project archive export failed") from exc
    return {**metadata, "database_bytes": size, "sha256": checksum, "status": "exported", "path": str(target),
            "compression": codec, "archive_bytes": archive_bytes}


def verify_project_archive(source, *, require_private_projection=False):
    """Validate integrity and project scope without recovering a visible file."""
    source = _source_path(source)
    with tempfile.TemporaryDirectory(prefix="alp-verify-") as directory:
        result = _unpack(source, Path(directory) / "verify.sqlite3",
                         require_private_projection=require_private_projection)
    return {**result, "status": "verified"}


def restore_project_archive(source, destination):
    """Recover the archive's standalone SQLite file, never a Runtime database."""
    source = _source_path(source)
    target = _new_path(destination)
    require_no_sqlite_companions(target)
    try:
        with tempfile.TemporaryDirectory(prefix=".alp-restore-", dir=target.parent) as directory:
            staged = Path(directory) / "evidence.sqlite3"
            result = _unpack(source, staged)
            require_no_sqlite_companions(target)
            _publish(staged, target)
    except ContractError:
        raise
    except (OSError, ValueError) as exc:
        raise ContractError("project archive recovery failed") from exc
    return {**result, "status": "restored", "path": str(target)}
