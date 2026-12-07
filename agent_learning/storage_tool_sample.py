"""Sample repeated and reused tool parameters without altering events."""

import json
import sqlite3

from .event_capture import projected_evidence
from .runtime import encode
from .tool_event_input import SOURCE_FIELD, logical_payload


_TOOL_PAIRS = """
WITH recent AS (
    SELECT rowid AS position, id, project, conversation, operation, created, agent,
           assignment_id, task_id, task_revision, task_write_version, execution_epoch,
           outcome, payload
    FROM events INDEXED BY events_project_type
    WHERE project = ? AND type = 'PostToolUse'
    ORDER BY rowid DESC LIMIT ?
)
SELECT post.id, pre.id, post.payload, pre.payload, operation.host_epoch, operation.tool_name
FROM recent post
LEFT JOIN operations operation
    ON operation.project = post.project AND operation.id = post.operation
    AND operation.conversation = post.conversation AND operation.agent IS post.agent
    AND operation.conflict = 0 AND operation.decision <> 'denied'
LEFT JOIN events pre
    ON pre.rowid = (
        SELECT e.rowid FROM events e INDEXED BY events_operation
        WHERE e.project = post.project AND e.operation = post.operation
          AND e.conversation = post.conversation AND e.type = 'PreToolUse'
          AND e.created <= post.created AND e.rowid < post.position
        ORDER BY e.rowid DESC LIMIT 1
    )
    AND pre.agent IS post.agent AND pre.assignment_id IS post.assignment_id
    AND pre.task_id IS post.task_id AND pre.task_revision IS post.task_revision
    AND pre.task_write_version IS post.task_write_version AND pre.execution_epoch IS post.execution_epoch
    AND pre.outcome NOT IN ('denied', 'conflict') AND post.outcome NOT IN ('denied', 'conflict')
"""


def _invalid_json_constant(value):
    raise ValueError("non-JSON numeric constant")


def _read_body(text, epoch):
    if not isinstance(text, str) or type(epoch) is not int:
        return None
    try:
        body = json.loads(text, parse_constant=_invalid_json_constant)
    except (ValueError, RecursionError):
        return None
    if (not isinstance(body, dict) or type(body.get("host_epoch")) is not int or body["host_epoch"] != epoch
            or body.get("account_context_changed") or body.get("operation_conflict") or body.get("legacy_name_conflict")):
        return None
    return body


def _input_bytes(body, stored_text, *, full_payload=True):
    """Count byte equality only when the stored JSON uses the current codec."""
    value = body.get("tool_input")
    if not isinstance(value, (dict, list, str)):
        return None
    try:
        if projected_evidence(body if full_payload else value) or encode(body) != stored_text:
            return None
        return encode(value).encode("utf-8")
    except (ValueError, RecursionError):
        return None


def sample_tool_parameters(db, project, sample_limit):
    """Return sample counts and logical UTF-8 bytes within one project."""
    if type(sample_limit) is not int or not 0 <= sample_limit <= 2000:
        raise ValueError("tool sample limit must be an integer from 0 to 2000")
    sample = {"status": "ok", "sampled_post": 0, "paired": 0,
              "equal_input_pairs": 0, "repeated_input_bytes": 0, "paired_payload_bytes": 0,
              "reused_input_pairs": 0, "saved_input_bytes": 0}
    if sample_limit == 0:
        return sample
    try:
        # The project/type index supplies a rowid-ordered slice without sorting
        # past callbacks. Pairing stays inside that operation and conversation.
        for post_id, pre_id, post_text, pre_text, epoch, tool_name in db.execute(_TOOL_PAIRS, (project, sample_limit)):
            sample["sampled_post"] += 1
            if pre_text is None:
                continue
            pre, post = _read_body(pre_text, epoch), _read_body(post_text, epoch)
            if pre is None or post is None:
                continue
            pre_name = pre.get("tool_name")
            if (not isinstance(pre_name, str) or not pre_name.strip() or pre_name != post.get("tool_name")
                    or (tool_name is not None and pre_name != tool_name)):
                continue
            try:
                post_bytes = len(post_text.encode("utf-8"))
                pair_bytes = len(pre_text.encode("utf-8")) + post_bytes
            except UnicodeError:
                continue
            sample["paired"] += 1
            sample["paired_payload_bytes"] += pair_bytes
            if SOURCE_FIELD in post:
                if post[SOURCE_FIELD] != pre_id or "tool_input" in post:
                    continue
                hydrated = logical_payload(db, project, post_id, post_text)
                logical_body = _read_body(hydrated, epoch)
                pre_input = _input_bytes(pre, pre_text, full_payload=False)
                if (pre_input is not None and logical_body is not None
                        and _input_bytes(logical_body, hydrated, full_payload=False) == pre_input):
                    saved = len(hydrated.encode("utf-8")) - post_bytes
                    if saved > 0:
                        sample["reused_input_pairs"] += 1
                        sample["saved_input_bytes"] += saved
            else:
                pre_input = _input_bytes(pre, pre_text)
                if pre_input is not None and pre_input == _input_bytes(post, post_text):
                    sample["equal_input_pairs"] += 1
                    sample["repeated_input_bytes"] += len(pre_input)
    except sqlite3.OperationalError as error:
        if str(error).lower().startswith(("no such table:", "no such index:", "no such column:")):
            return {"status": "unavailable", "reason": "schema_unavailable"}
        raise
    return sample
