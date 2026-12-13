"""Bounded, read-only explanations for stages waiting for their original Stop.

This projection never seals a stage or borrows a later delivery's receipt. A
bounded event tail cannot prove absence outside its coverage, so that case is
explicitly unknown. No public text, task goal or captured payload is read.
"""
from __future__ import annotations

from collections import Counter
import math
import sqlite3


SAMPLE_LIMIT = 8
EVENT_SCAN_LIMIT = 128
_AG_UNKNOWN = "antigravity_stop_metadata_unavailable"
_UNKNOWN = frozenset({"boundary_unverified", "stop_lookup_limited", "unassigned_stop", _AG_UNKNOWN})
_AG_REASONS = {
    "native_error": "antigravity_stop_error",
    "not_terminal": "antigravity_stop_not_terminal",
    "boundary_unverified": "antigravity_stop_boundary_unverified",
    "public_missing": "antigravity_stop_public_missing",
    "public_partial": "antigravity_stop_public_partial",
}


def _identity(value):
    return value if isinstance(value, str) and 0 < len(value) <= 250 else None


def _number(value):
    return value if type(value) in (int, float) and math.isfinite(value) else None


def _version(value):
    return value if type(value) is int and value >= 0 else None


def _matches_delivery(event, phase):
    return bool(event and event["source_available"] and event["project"] == phase["project"]
        and event["conversation"] == phase["conversation"]
        and event["agent"] is None and event["task_status"] == "delivered"
        and event["task_id"] == phase["task_id"] and event["task_revision"] == phase["task_revision"]
        and event["task_write_version"] == phase["delivery_version"]
        and event["created"] >= phase["start_time"])


def _matches_stop(event, phase):
    return (_matches_delivery(event, phase) and event["type"] == "Stop"
            and (phase["pinned_phase"] is None or phase["pinned_stop"] == event["id"]))


def _unassigned_after(phase, events):
    """A hint from the bounded metadata tail only. Don't infer proof or eligibility."""
    for event in reversed(events):
        if event["created"] < phase["created"] or event["agent"] is not None:
            continue
        if event["type"] in {"UserPromptSubmit", "SessionStart", "Interrupt"}:
            break
        if event["type"] == "TaskUpdate" and not _matches_delivery(event, phase):
            break
        if event["type"] == "Stop":
            return event["source_available"] and event["task_id"] is None
    return False


def _antigravity_reason(events, phase):
    for event in events:
        if _matches_delivery(event, phase):
            return _AG_REASONS.get(event["native_result"], _AG_UNKNOWN)
    if any(e["source_available"] and e["type"] == "AntigravityStop" and e["agent"] is None
           and e["created"] >= phase["created"] for e in events):
        return "antigravity_stop_other_delivery"
    return None


def _terminal_query(runtime):
    # Diagnostics are deliberately metadata-only. Fresh seal and packet
    # admission separately check links to invalidated public response sources.
    fields = ("e.id,e.project,e.conversation,e.type,e.agent,e.task_status,e.task_id,"
              "e.task_revision,e.task_write_version,e.created,(e.outcome!='invalidated') source_available")
    if runtime.host != "antigravity":
        select = "SELECT " + fields + " FROM events e"
        return select, select, ""
    from .antigravity_stop_diagnostics import STOP_FILTER, STOP_INDEX
    storage = {item[0] for item in runtime.db.execute("SELECT name FROM sqlite_master WHERE name IN (?,?)",
                                                      ("antigravity_stop_diagnostics", STOP_INDEX))}
    indexed = STOP_INDEX in storage
    source = "events e"
    if "antigravity_stop_diagnostics" in storage:
        fields += ",COALESCE(n.result,o.result) AS native_result"
        source += (" LEFT JOIN antigravity_stop_diagnostics n ON n.event_id=e.id AND n.project=e.project"
                   " LEFT JOIN antigravity_stop_diagnostics o ON o.public_stop_id=e.id AND o.project=e.project")
    else:
        fields += ",NULL AS native_result"
    filter_sql = " AND e." + STOP_FILTER if indexed else ""
    select = "SELECT " + fields + " FROM " + source
    tail = select.replace("FROM events e", "FROM events e INDEXED BY " + STOP_INDEX, 1) if indexed else select
    return select, tail, filter_sql


def _relation(row):
    if row["current_id"] is None:
        return "unavailable"
    if row["current_id"] != row["task_id"]:
        return "task_changed"
    if row["current_revision"] != row["task_revision"]:
        return "revision_changed"
    if row["current_status"] != "delivered":
        return "delivery_interrupted"
    if row["current_write_version"] != row["delivery_version"]:
        # A delivered-state fence can advance a write without being another
        # logical delivery. Do not diagnose a missing receipt from that alone.
        return "snapshot_advanced"
    return "same_delivery"


def delivery_boundary_diagnostics(runtime, project):
    """Describe at most eight latest awaiting stages in this project/host.

    Counts describe this sample, not a total queue count. Historical epochs
    stay visible as historical and never use current capture or recovery.
    """
    result = {"checked": True, "sample_limit": SAMPLE_LIMIT, "sampled": 0, "truncated": False,
              "event_scan_limit": EVENT_SCAN_LIMIT, "counts": {}, "unknown_count": 0,
              "items": [], "counts_scope": "sample"}
    try:
        return _diagnose(runtime, project, result)
    except (sqlite3.Error, TypeError, ValueError, OverflowError):
        # Optional diagnostics must not prevent settings/queue inspection when
        # a legacy table or the read budget is unavailable. Never reveal SQL.
        return {**result, "checked": False, "sampled": 0, "counts": {}, "unknown_count": None,
                "items": [], "reason": "diagnostics_unavailable"}


def _diagnose(runtime, project, result):
    host = runtime._session_scope()
    session, governance = runtime.session_epoch(), runtime.host_epoch()
    has_pins = runtime.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                                  "AND name='phase_delivery_turns'").fetchone()
    phase_field, stop_field = ("b.phase_id", "b.stop_event") if has_pins else ("NULL", "NULL")
    pin_join = "LEFT JOIN phase_delivery_turns b ON b.phase_id=p.id " if has_pins else ""
    rows = runtime.db.execute("SELECT p.*,t.id AS current_id,t.revision AS current_revision,"
        "t.write_version AS current_write_version,t.status AS current_status,"
        f"{phase_field} AS pinned_phase,{stop_field} AS pinned_stop "
        "FROM review_phases p LEFT JOIN tasks t ON t.project=p.project AND t.conversation=p.conversation "
        + pin_join +
        "WHERE p.project=? AND p.host_scope=? AND p.state='awaiting_stop' "
        "ORDER BY p.created DESC,p.rowid DESC LIMIT ?", (project, host, SAMPLE_LIMIT + 1)).fetchall()
    result["truncated"] = len(rows) > SAMPLE_LIMIT
    rows = rows[:SAMPLE_LIMIT]
    terminal_sql, tail_sql, terminal_filter = _terminal_query(runtime) if rows else ("", "", "")
    antigravity = runtime.host == "antigravity"
    tails = {}
    for row in rows:
        item = {"phase_id": _identity(row["id"]), "conversation_id": _identity(row["conversation"]),
                "task_id": _identity(row["task_id"]), "task_revision": _version(row["task_revision"]),
                "delivery_version": _version(row["delivery_version"]), "created": _number(row["created"]),
                "reason": "boundary_unverified", "current_task_relation": _relation(row),
                "stop_observed": None, "request_pending": False, "attempts": None}
        result["items"].append(item)
        if (row["session_epoch"], row["governance_epoch"]) != (session, governance):
            item["reason"] = "historical_boundary"
            continue
        if (not runtime.owns_conversation(row["conversation"]) or item["phase_id"] is None
                or item["task_id"] is None or item["conversation_id"] is None
                or item["task_revision"] is None or item["delivery_version"] is None
                or _number(row["start_time"]) is None or row["event_id"] is not None):
            continue
        request = runtime.db.execute("SELECT project,host_scope,session_epoch,governance_epoch,event_id,attempts "
            "FROM phase_seal_requests WHERE phase_id=?", (row["id"],)).fetchone()
        if request is not None:
            item["request_pending"] = True
            if (request["project"], request["host_scope"], request["session_epoch"], request["governance_epoch"]) \
                    != (project, host, session, governance):
                continue
            stop = runtime.db.execute(terminal_sql + " WHERE e.project=? AND e.id=?",
                                      (project, request["event_id"])).fetchone()
            if not _matches_stop(stop, row):
                continue
            if antigravity and stop["native_result"] != "complete":
                item["reason"] = _AG_REASONS.get(stop["native_result"], _AG_UNKNOWN)
                continue
            attempts = request["attempts"]
            item.update(stop_observed=True, attempts=attempts if type(attempts) is int and attempts >= 0 else None,
                        reason="local_seal_retry" if type(attempts) is int and attempts > 0 else "awaiting_local_seal")
            continue
        conversation = row["conversation"]
        if conversation not in tails:
            # Reuse one indexed metadata tail for stages of the same chat.
            # Read at most limit+1 rows, even when no exact Stop exists.
            first = min(phase["start_time"] for phase in rows if phase["conversation"] == conversation
                        and _number(phase["start_time"]) is not None)
            tails[conversation] = runtime.db.execute(tail_sql + " WHERE e.project=? AND e.conversation=? "
                "AND e.created>=?" + terminal_filter + " ORDER BY e.created DESC,e.rowid DESC LIMIT ?",
                (project, conversation, first, EVENT_SCAN_LIMIT + 1)).fetchall()
        tail = tails[conversation]
        events = [event for event in tail if event["created"] >= row["start_time"]]
        if any(_matches_stop(event, row) and (not antigravity or event["native_result"] == "complete")
               for event in events[:EVENT_SCAN_LIMIT]):
            item.update(reason="awaiting_local_seal", stop_observed=True)
        elif (runtime.host == "codex" and row["pinned_phase"] is None
              and (len(events) <= EVENT_SCAN_LIMIT or events[-1]["created"] < row["created"])
              and _unassigned_after(row, events[:EVENT_SCAN_LIMIT])):
            item["reason"] = "unassigned_stop"
        elif len(events) > EVENT_SCAN_LIMIT:
            item["reason"] = "stop_lookup_limited"
        else:
            item["stop_observed"] = False
            native_reason = _antigravity_reason(events, row) if antigravity else None
            if native_reason:
                item["reason"] = native_reason
                if native_reason == _AG_UNKNOWN:
                    item["stop_observed"] = None
                continue
            if item["current_task_relation"] == "unavailable":
                continue
            advanced = runtime.host == "codex" and any(
                e["agent"] is None and e["type"] == "UserPromptSubmit" and e["source_available"]
                and e["created"] > row["created"] for e in events)
            interrupted = item["current_task_relation"] in {"task_changed", "revision_changed", "delivery_interrupted"}
            item["reason"] = "missing_host_stop_after_boundary" if advanced or interrupted else "awaiting_host_stop"
    result.update(sampled=len(result["items"]),
                  counts=dict(Counter(item["reason"] for item in result["items"])),
                  unknown_count=sum(item["reason"] in _UNKNOWN for item in result["items"]))
    return result
