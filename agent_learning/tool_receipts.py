"""Shared read-only binding and status rules for a retained PreToolUse (e)."""
from __future__ import annotations

import math


# A late callback still belongs to the original task, assignment and agent.
# Never join on just the operation ID or the current task.
RECEIPT_JOIN = """
    LEFT JOIN operations o
      ON o.project=e.project AND o.id=e.operation AND o.conversation=e.conversation
      AND o.agent IS e.agent AND o.assignment_id IS e.assignment_id AND o.task_id IS e.task_id
      AND o.task_revision IS e.task_revision AND o.task_write_version IS e.task_write_version
      AND o.execution_epoch IS e.execution_epoch
    LEFT JOIN events last
      ON last.id=o.last_event AND last.project=o.project AND last.operation=o.id
      AND last.conversation=o.conversation AND last.agent IS o.agent AND last.assignment_id IS o.assignment_id
      AND last.task_id IS o.task_id AND last.task_revision IS o.task_revision
      AND last.task_write_version IS o.task_write_version AND last.execution_epoch IS o.execution_epoch
"""
RECEIPT_COLUMNS = "e.id,e.outcome,o.decision,o.state,o.observation,o.conflict,last.id,last.type,last.outcome"


def receipt_status(pre, outcome, decision, state, observation, conflict, last, kind, result):
    if conflict or "conflict" in (outcome, result, state, observation):
        return "conflict"
    if outcome == "denied" or decision == "denied":
        return "denied"
    if decision in ("allowed", "observed") and "invalidated" not in (outcome, result):
        if kind == "PreToolUse" and last == pre:
            return {"started": "awaiting_post", "unknown": "missing_post_unknown"}.get(state, "unlinked")
        if kind == "PostToolUse":
            if state == observation == result and state in ("succeeded", "failed", "running", "call_completed"):
                return state
            return "post_unknown"
    return "unlinked"


def interval_seconds(start, end, now):
    """Wall-clock callback timestamps are not command execution durations."""
    if (type(start) in (int, float) and type(end) in (int, float) and 0 <= start <= end <= now
            and math.isfinite(end)):
        return end - start
    return None
