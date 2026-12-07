"""Store one copy of an identical, independently observed tool input."""

import json


SOURCE_FIELD = "_tool_input_from"
_MIN_INPUT_CHARS = 128


def _shared_input(pre_text, post, input_digest):
    from .event_capture import projected_evidence
    from .runtime import digest

    try:
        pre = json.loads(pre_text)
    except (ValueError, RecursionError):
        return None
    decision = pre.get("control_decision") if isinstance(pre, dict) else None
    if (not isinstance(decision, dict) or decision.get("decision") not in {"allowed", "observed"}
            or "tool_input" not in pre
            or not isinstance(pre.get("tool_name"), str) or not pre["tool_name"].strip()
            or pre["tool_name"] != post.get("tool_name")
            or type(post.get("host_epoch")) is not int or pre.get("host_epoch") != post["host_epoch"]
            or type(pre.get("host_epoch")) is not int
            or pre.get("account_context_changed") or post.get("account_context_changed")
            or pre.get("operation_conflict") or post.get("operation_conflict")
            or post.get("legacy_name_conflict")):
        return None
    value = pre["tool_input"]
    if not isinstance(value, (dict, list, str)) or projected_evidence(value) or digest(value) != input_digest:
        return None
    return value


def compact_payload(db, text, input_digest, pre_id, scope):
    """Share the exact redacted projection without changing capture or evidence digests."""
    from .runtime import encode

    if not pre_id or not input_digest or len(text) < _MIN_INPUT_CHARS:
        return text
    post = json.loads(text)
    value = post.get("tool_input")
    if (not isinstance(value, (dict, list, str)) or len(encode(value)) < _MIN_INPUT_CHARS
            or type(post.get("host_epoch")) is not int):
        return text
    row = db.execute(
        "SELECT payload FROM events WHERE id=? AND type='PreToolUse' AND outcome!='invalidated' "
        "AND outcome NOT IN ('denied','conflict') AND tool_input_digest=? "
        "AND project=? AND conversation=? AND operation=? AND agent IS ? AND task_id IS ? "
        "AND task_revision IS ? AND task_write_version IS ? AND execution_epoch IS ? AND assignment_id IS ?",
        (pre_id, input_digest, *scope)).fetchone()
    if row is None:
        return text
    match = _shared_input(row[0], post, input_digest)
    if match is None or encode(match) != encode(value):
        return text
    post.pop("tool_input")
    post[SOURCE_FIELD] = pre_id
    return encode(post)


def logical_payload(db, project, event_id, text, *, strict=False):
    """Read the original projection. Each callback asserted the input independently."""
    from .runtime import ContractError, encode

    if not text or f'"{SOURCE_FIELD}"' not in text:
        return text
    post = json.loads(text)
    if not isinstance(post, dict) or SOURCE_FIELD not in post:
        return text
    pre_id = post.pop(SOURCE_FIELD)
    value = None
    if isinstance(pre_id, str) and "tool_input" not in post:
        row = db.execute(
            "SELECT pre.payload,post.tool_input_digest FROM events post JOIN events pre ON pre.id=? "
            "AND pre.project=post.project AND pre.conversation=post.conversation AND pre.operation=post.operation "
            "AND pre.agent IS post.agent AND pre.assignment_id IS post.assignment_id AND pre.task_id IS post.task_id "
            "AND pre.task_revision IS post.task_revision AND pre.task_write_version IS post.task_write_version "
            "AND pre.execution_epoch IS post.execution_epoch AND pre.tool_input_digest=post.tool_input_digest "
            "AND pre.rowid<post.rowid AND pre.type='PreToolUse' "
            "WHERE post.project=? AND post.id=? AND post.type='PostToolUse' AND post.payload=?",
            (pre_id, project, event_id, text)).fetchone()
        if row is not None:
            value = _shared_input(row[0], post, row[1])
    # Retiring the Pre observation does not retire the independently supplied
    # Post input. The former still holds the physical bytes in the local log.
    if value is not None:
        post["tool_input"] = value
    elif strict:
        raise ContractError("tool input reference could not be verified")
    else:
        post["tool_input"] = None
        post["truncated"] = True
    return encode(post)
