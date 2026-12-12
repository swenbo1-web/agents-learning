"""Verify a Codex delivery whose native turn had no UserPromptSubmit.

Only the parent task_update operation can witness the transition. Times limit
the indexed scan. Identity comes from the persisted operation, task versions,
event order and native turn. No prompt or public text is reconstructed.
"""
from __future__ import annotations

import json

from .phase_turns import _key
from .public_observations import observed_public


_UPDATE = "mcp__agent_learning__task_update"
_LIMIT = 64


def _witness(db, phase, turn, stop_id):
    """Return one uninterrupted Pre -> TaskUpdate -> Post, or fail closed."""
    # Only a short suffix around delivery is relevant. Keep SQL bounded even
    # with a long-running task or very busy child agents. Include equal times.
    project, chat = phase["project"], phase["conversation"]
    query = ("SELECT e.rowid seq,e.id,e.type,e.agent,e.operation,e.created,o.tool_name,"
             "o.task_id,o.task_write_version FROM events e INDEXED BY events_scope "
             "LEFT JOIN operations o ON o.project=e.project AND o.id=e.operation "
             "WHERE e.project=? AND e.conversation=? AND e.created")
    before = db.execute(query + "<=? ORDER BY e.created DESC,e.rowid DESC LIMIT ?",
                        (project, chat, phase["created"], _LIMIT)).fetchall()
    after = db.execute(query + ">? ORDER BY e.created,e.rowid LIMIT ?",
                       (project, chat, phase["created"], _LIMIT + 1)).fetchall()
    rows = [e for e in (*reversed(before), *after) if e["agent"] is None and e["type"] in {
        "TaskUpdate", "PreToolUse", "PostToolUse", "UserPromptSubmit", "Interrupt", "SessionStart", "Stop"}]
    if stop_id is not None:
        stop = next((i for i, e in enumerate(rows) if e["id"] == stop_id and e["type"] == "Stop"), None)
        if stop is None:
            return None
        rows = rows[:stop]
    elif len(after) > _LIMIT:
        return None
    if any(left["seq"] >= right["seq"] for left, right in zip(rows, rows[1:])):
        return None
    pos = max((i for i, e in enumerate(rows) if e["type"] == "TaskUpdate"), default=-1)
    if pos < 1 or pos + 1 >= len(rows):
        return None
    pre, update, post = rows[pos - 1:pos + 2]
    if (pre["type"] != "PreToolUse" or post["type"] != "PostToolUse" or not pre["operation"]
            or pre["operation"] != post["operation"] or pre["created"] < phase["start_time"]
            or update["created"] > phase["created"] or post["created"] < phase["created"]):
        return None
    # Two overlapping task updates expecting the same version cannot be
    # disambiguated by choosing the one nearest in time.
    done = set()
    for e in reversed(rows[:pos - 1]):
        if e["type"] == "PostToolUse":
            done.add(e["operation"])
        if (e["type"] == "PreToolUse" and e["tool_name"] == _UPDATE and e["operation"] not in done
                and e["task_id"] == phase["task_id"] and e["task_write_version"] == phase["delivery_version"] - 1):
            return None
    # Allow a same-turn handoff after delivery, but do not sweep a new turn's
    # in-flight tools when an earlier Stop arrives late.
    for e in rows[pos + 2:]:
        if e["type"] in {"Interrupt", "UserPromptSubmit", "SessionStart"}:
            return None
        if e["type"] in {"Stop", "PreToolUse"}:
            data = json.loads(db.execute("SELECT payload FROM events WHERE id=?", (e["id"],)).fetchone()[0])
            seen = data.get("turn_id") if isinstance(data, dict) else None
            if not _key(seen) or (seen == turn if e["type"] == "Stop" else seen != turn):
                return None
    return pre, update, post


def _matches_operation(db, phase, turn, witness):
    pre, update, post = witness
    project, chat, tid = phase["project"], phase["conversation"], phase["task_id"]
    rev, version, epoch = phase["task_revision"], phase["delivery_version"], phase["session_epoch"]
    states = db.execute("SELECT status,execution_epoch FROM task_states WHERE project=? AND conversation=? "
                        "AND id=? AND revision=? AND write_version IN (?,?) ORDER BY write_version",
                        (project, chat, tid, rev, version - 1, version)).fetchall()
    if (len(states) != 2 or states[0][0] != "active" or states[1][0] != "delivered"
            or states[1][1] != states[0][1] + 1):
        return False
    if not db.execute("SELECT 1 FROM events WHERE project=? AND id=? AND conversation=? AND agent IS NULL "
                      "AND assignment_id IS NULL AND task_id=? AND task_revision=? AND task_write_version=? "
                      "AND task_status='delivered' AND execution_epoch=? AND outcome!='invalidated'",
                      (project, update["id"], chat, tid, rev, version, states[1][1])).fetchone():
        return False
    op = db.execute("SELECT observation FROM operations WHERE project=? AND id=? AND conversation=? "
                    "AND agent IS NULL AND assignment_id IS NULL AND host_epoch=? AND tool_name=? "
                    "AND task_id=? AND task_revision=? AND task_write_version=? AND execution_epoch=? "
                    "AND decision IN ('allowed','observed') AND conflict=0 AND last_event=? "
                    "AND state=observation AND observation IN ('call_completed','succeeded')",
                    (project, pre["operation"], chat, epoch, _UPDATE, tid, rev, version - 1, states[0][1],
                     post["id"])).fetchone()
    if not op:
        return False
    events = db.execute("SELECT * FROM events INDEXED BY events_operation WHERE project=? AND operation=? "
                        "ORDER BY rowid LIMIT 3", (project, pre["operation"])).fetchall()
    if (len(events) != 2 or events[0]["id"] != pre["id"] or events[1]["id"] != post["id"]
            or events[0]["outcome"] != "unknown" or events[1]["outcome"] != op[0]
            or not events[0]["tool_input_digest"] or events[0]["tool_input_digest"] != events[1]["tool_input_digest"]):
        return False
    args = None
    for event in events:
        if (event["conversation"], event["task_id"], event["task_revision"], event["task_write_version"],
                event["execution_epoch"], event["assignment_id"], event["task_status"]) != (
                chat, tid, rev, version - 1, states[0][1], None, "active"):
            return False
        payload = json.loads(event["payload"])
        if (not isinstance(payload, dict) or payload.get("tool_name") != _UPDATE
                or type(payload.get("host_epoch")) is not int or payload["host_epoch"] != epoch
                or payload.get("turn_id") != turn):
            return False
        if event["type"] == "PreToolUse":
            args = payload.get("tool_input")
    return (isinstance(args, dict) and args.get("status") == "delivered"
            and args.get("expected_task_id") == tid and type(args.get("expected_write_version")) is int
            and args["expected_write_version"] == version - 1 and args.get("expected_revision", rev) == rev
            and args.get("conversation_id", chat) == chat and not args.get("new_task") and not args.get("resume"))


def verify_delivery(db, phase, turn, *, stop_id=None, root=None):
    """Read-only proof shared by a new native Stop and historical diagnostics.

    Return the matching Pre event id. Historical checks end at the specified
    unassigned Stop and cannot borrow a later task or a later reply.
    """
    key = _key(turn)
    if (not key or "...[truncated]..." in turn or not phase["host_scope"].startswith("codex:")
            or phase["state"] != "awaiting_stop"
            or phase["event_id"] is not None):
        return None
    if db.execute("SELECT 1 FROM phase_delivery_turns WHERE phase_id=?", (phase["id"],)).fetchone():
        return None
    if db.execute("SELECT 1 FROM phase_delivery_turns b JOIN review_phases p ON p.id=b.phase_id "
                  "WHERE b.turn_key=? AND p.project=? AND p.host_scope=? AND p.conversation=? LIMIT 1",
                  (key, phase["project"], phase["host_scope"], phase["conversation"])).fetchone():
        return None
    try:
        if root is None:
            root = db.execute("SELECT turn_key,recent_turn_keys,closed FROM phase_root_turns "
                              "WHERE project=? AND host_scope=? AND conversation=? AND session_epoch=? "
                              "AND governance_epoch=?", (phase["project"], phase["host_scope"], phase["conversation"],
                                                         phase["session_epoch"], phase["governance_epoch"])).fetchone()
        if root:
            recent = json.loads(root["recent_turn_keys"])
            if not root["closed"] or not isinstance(recent, list) or key == root["turn_key"] or key in recent:
                return None
        if stop_id is not None:
            if not db.execute("SELECT 1 FROM review_phases p JOIN host_scopes h ON h.scope=p.host_scope "
                              "JOIN host_state g ON g.id=1 WHERE p.id=? AND p.host_scope=? AND p.project=? "
                              "AND p.session_epoch=h.epoch AND p.governance_epoch=g.epoch AND p.session_epoch=? "
                              "AND p.governance_epoch=? AND p.state='awaiting_stop' AND p.event_id IS NULL",
                              (phase["id"], phase["host_scope"], phase["project"], phase["session_epoch"],
                               phase["governance_epoch"])).fetchone():
                return None
            row = db.execute("SELECT payload FROM events WHERE id=? AND project=? AND conversation=? "
                             "AND type='Stop' AND agent IS NULL AND task_id IS NULL AND assignment_id IS NULL "
                             "AND outcome='reported' AND created>=?", (stop_id, phase["project"],
                             phase["conversation"], phase["created"])).fetchone()
            payload = json.loads(row[0]) if row else None
            if (not observed_public("Stop", payload, require_complete=True) or payload.get("turn_id") != turn
                    or type(payload.get("host_epoch")) is not int or payload["host_epoch"] != phase["session_epoch"]):
                return None
        witness = _witness(db, phase, turn, stop_id)
        if witness and _matches_operation(db, phase, turn, witness):
            return witness[0]["id"]
    except (ValueError, TypeError, RecursionError):
        pass  # Malformed projections cannot supply an identity.
    return None
