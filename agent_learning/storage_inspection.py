"""Read-only, project-scoped reports for the shared SQLite store."""
from __future__ import annotations

from pathlib import Path
import sqlite3
import time

from .host_sessions import host_scope_key
from .runtime import ContractError
from .storage_counters import read_event_counters
from .workspace_links import open_workspace_link_view, workspace_project


_SECONDS_PER_DAY = 86_400
_QUERY_SECONDS = 8.0
_BODY_TABLES = ("work_memories", "history_materials", "knowledge", "candidates")


def _number(name, value, minimum, maximum):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ContractError(f"{name} must be an integer in {minimum}..{maximum}")


def _file_bytes(path):
    try:
        return path.stat().st_size
    except FileNotFoundError:
        return None


def _shared_database(db, home):
    # SQLite page counts describe the database snapshot. File lengths describe
    # the shared files beside it and can change as other connections write.
    page_size = db.execute("PRAGMA page_size").fetchone()[0]
    path = home / "runtime.sqlite3"
    return {
        "scope": "shared_database",
        "main_file_bytes": _file_bytes(path),
        "wal_file_bytes": _file_bytes(home / "runtime.sqlite3-wal") or 0,
        "database_page_bytes": page_size * db.execute("PRAGMA page_count").fetchone()[0],
        "freelist_page_bytes": page_size * db.execute("PRAGMA freelist_count").fetchone()[0],
    }


def _events(db, project, cutoff):
    counters = read_event_counters(db, project, cutoff)
    if counters is None:
        rows = [dict(row) for row in db.execute(
            "SELECT type, COUNT(*) AS rows, COALESCE(SUM(bytes),0) AS payload_bytes, "
            "COALESCE(SUM(created>=?),0) AS recent_rows, "
            "COALESCE(SUM(CASE WHEN created>=? THEN bytes ELSE 0 END),0) AS recent_payload_bytes "
            "FROM (SELECT type, created, length(CAST(payload AS BLOB)) AS bytes "
            "FROM events WHERE project=?) GROUP BY type ORDER BY payload_bytes DESC, type",
            (cutoff, cutoff, project),
        )]
        source, recent_error = "event_scan", None
    else:
        rows, recent_error = counters
        source = "incremental_counters"
    totals = {name: sum(row[name] for row in rows) for name in ("rows", "payload_bytes")}
    recent_fields = ("recent_rows", "recent_payload_bytes")
    totals.update({name: None if recent_error else sum(row[name] for row in rows) for name in recent_fields})
    top_types = rows[:10]
    if recent_error:
        for row in top_types:
            row.update(dict.fromkeys(recent_fields))
        totals.update(status="partial", recent_status="unavailable", recent_reason=recent_error)
    return {**totals, "source": source, "top_types": top_types}


def _body_usage(db, table, project):
    return dict(db.execute(f"SELECT COUNT(*) AS rows, "
                           f"COALESCE(SUM(length(CAST(body AS BLOB))),0) AS payload_bytes "
                           f"FROM {table} WHERE project=?", (project,)).fetchone())


def _section(report, name, read):
    try:
        report[name] = {"status": "ok", **read()}
        if report[name]["status"] != "ok":
            report["status"] = "partial"
    except sqlite3.OperationalError as exc:
        message = str(exc).lower()
        if message == "interrupted":
            reason = "query_budget_exceeded"
        elif "locked" in message or "busy" in message:
            reason = "database_busy"
        elif "no such table" in message or "no such column" in message:
            reason = "schema_unavailable"
        else:
            raise ContractError("storage report query failed") from exc
        report[name] = {"status": "unavailable", "reason": reason}
        report["status"] = "partial"


def inspect_storage(home, workspace, *, host="codex", host_instance="default", days=7,
                    cleanup_days=None, tool_sample=800):
    """Inspect an explicitly selected registered project in a bounded read snapshot."""
    _number("--days", days, 1, 90)
    _number("--tool-sample", tool_sample, 0, 2000)
    if cleanup_days is not None:
        _number("--retain-days", cleanup_days, 1, 3650)
    if not workspace or not Path(workspace).is_absolute() or not Path(workspace).is_dir():
        raise ContractError("storage commands require an explicit absolute --workspace directory")
    host_scope_key(host, host_instance)
    with open_workspace_link_view(home, host=host, host_instance=host_instance) as view:
        db = view.db
        db.execute("BEGIN")
        project = workspace_project(view, workspace)
        as_of = time.time()
        report = {
            "status": "ok",
            "read_only": True,
            "mode": "cleanup_preview" if cleanup_days is not None else "usage",
            "project_id": project,
            "schema_version": db.execute("PRAGMA user_version").fetchone()[0],
            "as_of": as_of,
            "shared_database": _shared_database(db, view.home),
        }
        deadline = time.monotonic() + _QUERY_SECONDS

        def section(name, read, seconds):
            section_deadline = min(deadline, time.monotonic() + seconds)
            db.set_progress_handler(lambda: time.monotonic() >= section_deadline, 2000)
            _section(report, name, read)

        if cleanup_days is not None:
            from .storage_cleanup_preview import preview_cleanup
            cutoff = int(as_of) - cleanup_days * _SECONDS_PER_DAY
            report.update(retain_days=cleanup_days, cutoff=cutoff, filesystem_reclaim_bytes=None)
            section("diagnostics", lambda: preview_cleanup(db, project, cutoff), _QUERY_SECONDS)
            return report

        report.update(window_days=days, project_measurement="stored_payload_bytes")
        cutoff = as_of - days * _SECONDS_PER_DAY
        section("events", lambda: _events(db, project, cutoff), 2)
        for table in _BODY_TABLES:
            section(table, lambda: _body_usage(db, table, project), 1)
        section("active_knowledge", lambda: {"rows": db.execute(
            "SELECT COUNT(*) FROM active WHERE project=?", (project,)).fetchone()[0]}, .5)
        if tool_sample:
            from .storage_tool_sample import sample_tool_parameters
            section("tool_parameter_sample", lambda: sample_tool_parameters(db, project, tool_sample), 1.5)
        return report
