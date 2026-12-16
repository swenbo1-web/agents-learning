"""Operator-only quality report over an existing shared database."""
from __future__ import annotations

from collections import Counter
from pathlib import Path
import sqlite3
import time

from .host_sessions import host_scope_key
from .runtime import ContractError
from .storage_counters import read_event_counters
from .workspace_links import open_workspace_link_view, workspace_project


_PAGE = 50
_PROJECT_SECONDS = 2.5
_PAGE_SECONDS = 15.0


def _coverage(db, project):
    # Historical stages cannot be sealed using the current account's evidence.
    phases = db.execute("""
        SELECT p.host_scope, COUNT(*) AS waiting,
               SUM(CASE WHEN p.session_epoch=h.epoch AND p.governance_epoch=g.epoch THEN 1 ELSE 0 END) AS current,
               SUM(CASE WHEN h.epoch IS NULL OR g.epoch IS NULL THEN 1 ELSE 0 END) AS unknown
          FROM review_phases p LEFT JOIN host_scopes h ON h.scope=p.host_scope
          LEFT JOIN host_state g ON g.id=1
         WHERE p.project=? AND p.state='awaiting_stop' GROUP BY p.host_scope ORDER BY 1
    """, (project,)).fetchall()
    return [{"host_scope": scope, "current": current, "historical": total-current-unknown, "unknown": unknown}
            for scope, total, current, unknown in phases]


def _event_volume(db, project):
    # Existing counters only. Do not scan a multi-GB event table for a missing baseline.
    counters = read_event_counters(db, project, 0)
    if counters is None:
        return {"status": "counters_unavailable"}
    rows, _ = counters
    return {"status": "ok", "rows": sum(row["rows"] for row in rows),
            "payload_bytes": sum(row["payload_bytes"] for row in rows),
            "tool_payload_bytes": sum(row["payload_bytes"] for row in rows
                                      if row["type"] in ("PreToolUse", "PostToolUse"))}


def _project(db, project, now, deadline, deep_work, examples):
    from .quality_report import project_quality
    db.set_progress_handler(lambda: time.monotonic() >= deadline, 2000)
    try:
        db.execute("BEGIN")
        stages, volume = _coverage(db, project), _event_volume(db, project)
        result = project_quality(db, project, now=now, deep_work=deep_work, deadline=deadline, examples=examples)
        result.update(awaiting_stop=stages, events=volume, status="ok")
        if result["work"]["deadline_reached"]:
            result.update(status="partial", reason="work_query_budget_exceeded")
        elif not result["tool_receipts"]["available"]:
            result.update(status="partial", reason="tool_receipts_index_unavailable")
        return result
    except sqlite3.OperationalError as exc:
        message = str(exc).lower()
        reason = ("query_budget_exceeded" if "interrupted" in message else
                  "database_busy" if "locked" in message or "busy" in message else "query_unavailable")
    except (TypeError, ValueError, RecursionError, KeyError):
        reason = "invalid_projection"
    finally:
        db.set_progress_handler(None, 0)
        if db.in_transaction:
            db.rollback()
    return {"project_id": project, "status": "unavailable", "reason": reason}


def _page_summary(reports):
    """Never interpret skipped projects or unchecked bodies as clean records."""
    ready = [r for r in reports if r["status"] in ("ok", "partial")]
    stages = [stage for r in ready for stage in r["awaiting_stop"]]
    totals = {"projects_checked": sum(r["status"] == "ok" for r in ready),
              "projects_partial": sum(r["status"] == "partial" for r in ready),
              "projects_unavailable": len(reports) - len(ready),
              "projects_with_formal_knowledge": sum(r["formal"]["active"] > 0 for r in ready),
              "projects_with_event_counts": sum(r["events"]["status"] == "ok" for r in ready),
              "awaiting_stop": {key: sum(stage[key] for stage in stages)
                                for key in ("current", "historical", "unknown")}}
    for section, fields in (
        ("formal", ("active", "checked", "historical_scope", "with_findings", "exact_extra_items",
                    "same_content_groups")),
        ("review_priority", ("checked", "recommended")),
        ("candidates", ("pending", "pending_problem_missing", "pending_problem_changed",
                        "evidence_checked", "evidence_with_findings", "with_findings")),
        ("work", ("total", "checked", "with_findings")),
        ("context", ("outputs", "persistent_exact_repeats", "repeat_chars", "malformed")),
        ("tool_receipts", ("checked",)),
        ("task_continuity", ("quiet_active",)),
        ("events", ("rows", "payload_bytes", "tool_payload_bytes")),
    ):
        totals[section] = {key: sum(r[section][key] for r in ready) if ready and
                           all(r[section].get(key) is not None for r in ready) else None for key in fields}
    for section, fields in (("review_priority", ("by_reason",)),
                            ("tool_receipts", ("by_status", "post_unknown_by_tool")),
                            ("context", ("cards_by_kind", "repeats_by_kind", "repeat_chars_by_kind",
                                         "file_updates_by_evidence", "file_update_repeats_by_state",
                                         "file_update_repeat_chars_by_state"))):
        for field in fields:
            counts = Counter()
            for report in ready:
                counts.update(report[section][field])
            totals[section][field] = dict(counts)
        totals[section]["truncated"] = len(ready) < len(reports) or any(r[section]["truncated"] for r in ready)
    timings = [r["tool_receipts"]["intervals"] for r in ready if r["tool_receipts"]["available"]]
    totals["tool_receipts"]["intervals"] = None
    if timings:
        totals["tool_receipts"]["intervals"] = {
            **{key: sum(t[key] for t in timings) for key in ("paired_ge_60s", "awaiting_ge_60s", "invalid_clock")},
            **{key: max((t[key] for t in timings if t[key] is not None), default=None)
               for key in ("max_pre_to_post_s", "max_awaiting_s")}}
    return totals


def inspect_quality(home, workspace=None, *, all_projects=False, after=None, deep_work=False, examples=5,
                    host="codex", host_instance="default"):
    """One read snapshot per project; no initialization, backfill or network lookups."""
    host_scope_key(host, host_instance)
    if type(examples) is not int or not 0 <= examples <= 100:
        raise ContractError("--examples must be between 0 and 100")
    if all_projects:
        if workspace is not None:
            raise ContractError("choose --workspace or --all-projects, not both")
    elif after is not None or not workspace or not Path(workspace).is_absolute() or not Path(workspace).is_dir():
        raise ContractError("quality-report requires an absolute --workspace or --all-projects")
    with open_workspace_link_view(home, host=host, host_instance=host_instance) as view:
        db = view.db
        if all_projects:
            ids = [r[0] for r in db.execute("SELECT id FROM projects WHERE id>? ORDER BY id LIMIT ?",
                                           (after or "", _PAGE + 1))]
        else:
            ids = [workspace_project(view, workspace)]
        now, deadline = time.time(), time.monotonic() + _PAGE_SECONDS
        from .codex_receipts import journal_counts
        from .runtime import digest
        pending = journal_counts(view.home)
        reports = []
        for project in ids[:_PAGE]:
            start = time.monotonic()
            if reports and start >= deadline:
                break
            report = _project(db, project, now, min(start + _PROJECT_SECONDS, deadline), deep_work, examples)
            if "codex_writer" in report:
                report["codex_writer"]["journal_rows"] = pending[digest(project)] if pending is not None else None
            reports.append(report)
        more = len(ids) > len(reports)
        partial = any(item["status"] != "ok" or item["events"]["status"] != "ok" for item in reports)
        return {"status": "partial" if partial else "ok", "as_of": now, "read_only": True,
                "database_changes": db.total_changes, "scope": "registered" if all_projects else "workspace",
                "deep_work": deep_work, "page_summary": _page_summary(reports), "projects": reports,
                "next_after": reports[-1]["project_id"] if more else None}
