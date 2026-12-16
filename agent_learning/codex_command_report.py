"""Compare a single Codex turn to retained root Bash callbacks, without mutating evidence."""
from __future__ import annotations

from collections import Counter
from pathlib import Path
import time
from typing import NamedTuple

from .codex_command_items import command_items, with_app_server
from .runtime import ContractError
from .tool_receipts import RECEIPT_COLUMNS, RECEIPT_JOIN, interval_seconds, receipt_status
from .workspace_links import open_workspace_link_view, workspace_project


_EVENT_LIMIT = 2048
_TERMINAL = ("succeeded", "failed")


class Receipt(NamedTuple):
    status: str
    seconds: float | None
    start: float
    end: float | None
    pre_seq: int
    post_seq: int | None
    binding: tuple | None


def _snapshot(home, workspace, conversation, turn):
    # Bound the scan before inspecting JSON. No command, output or transcript
    # text is selected. Only consider the native root, never a child's call.
    with open_workspace_link_view(home) as view:
        db = view.db
        deadline = time.monotonic() + 2.5
        db.set_progress_handler(lambda: time.monotonic() >= deadline, 1000)
        db.execute("BEGIN")
        project, epoch = workspace_project(view, workspace), view.session_epoch()
        if not view.owns_conversation(conversation) or not db.execute(
                "SELECT 1 FROM session_projects WHERE project=? AND conversation=?",
                (project, conversation)).fetchone():
            raise ContractError("select a Codex conversation bound to this project")
        rows = db.execute(f"""
            WITH recent AS (
                SELECT rowid AS seq,type FROM events INDEXED BY events_scope
                WHERE project=? AND conversation=? ORDER BY created DESC,rowid DESC LIMIT ?
            )
            SELECT e.operation,e.created,last.created,e.rowid,last.rowid,
                   e.task_id,e.task_revision,e.task_write_version,e.execution_epoch,e.tool_input_digest,
                   CASE WHEN json_valid(last.payload) THEN
                     json_extract(last.payload,'$.turn_id')=?
                     AND json_type(last.payload,'$.host_epoch')='integer'
                     AND json_extract(last.payload,'$.host_epoch')=o.host_epoch
                     AND json_extract(last.payload,'$.tool_name')='Bash'
                     AND json_extract(last.payload,'$.receipt_only') IS NOT 1 END,
                   o.observation='unknown' AND o.state='unknown' AND last.outcome='unknown',
                   CASE WHEN json_valid(last.payload) THEN json_type(last.payload,'$.tool_response')='text' END,
                   {RECEIPT_COLUMNS}
            FROM recent r CROSS JOIN events e ON e.rowid=r.seq {RECEIPT_JOIN}
            WHERE r.type='PreToolUse' AND e.agent IS NULL AND e.assignment_id IS NULL
              AND o.tool_name='Bash' AND o.host_epoch=?
              AND CASE WHEN json_valid(e.payload) THEN
                json_extract(e.payload,'$.turn_id')=? AND json_type(e.payload,'$.host_epoch')='integer'
                AND json_extract(e.payload,'$.host_epoch')=o.host_epoch
                AND json_extract(e.payload,'$.tool_name')='Bash'
                AND json_extract(e.payload,'$.receipt_only') IS NOT 1 END
            ORDER BY r.seq DESC""", (project, conversation, _EVENT_LIMIT, turn, epoch, turn))
        calls = {}
        now = time.time()
        for row in rows:
            operation, start, end, pre_seq, post_seq = row[:5]
            identity = tuple(row[5:10])
            matched, unknown, text, *binding = row[10:]
            status = receipt_status(*binding)
            if (operation in calls or not matched or (status == "post_unknown" and not unknown)
                    or (post_seq is not None and post_seq < pre_seq)):
                status = "unlinked"
            elif status == "post_unknown" and not text:
                status = "nontext_post_unknown"
            seconds = None
            if status in (*_TERMINAL, "running", "call_completed", "post_unknown", "nontext_post_unknown"):
                seconds = interval_seconds(start, end, now)
            calls[operation] = Receipt(status, seconds, start, end, pre_seq, post_seq,
                                       identity if None not in identity else None)
        if not calls:
            raise ContractError("no recent Codex root Bash receipts for this turn and account")
        return (project, epoch), calls


def _compare(calls, native):
    by_hook, by_native, resolved = Counter(), Counter(), Counter()
    disagreements, long, failed, later_success = 0, [], {}, []
    terminal_without_post, failures = Counter(), []
    without_native = Counter()
    unmatched_native = Counter(item.cwd_scope for op, item in native.items() if op not in calls)
    for operation, receipt in sorted(calls.items(), key=lambda pair: pair[1].pre_seq):
        status, seconds = receipt.status, receipt.seconds
        by_hook[status] += 1
        if operation not in native:
            without_native[status] += 1
            continue
        item = native[operation]
        outcome, duration, code, input_key = item.outcome, item.duration_ms, item.exit_code, item.input_key
        by_native[outcome] += 1
        if outcome in _TERMINAL:
            if outcome == "failed":
                failures.append({"operation": operation[:16], "exit_code": code,
                                 "duration_ms": duration, "hook": status})
            if status == "post_unknown":
                resolved[outcome] += 1
            elif status in ("awaiting_post", "missing_post_unknown"):
                terminal_without_post[status] += 1
            elif status in _TERMINAL and status != outcome:
                disagreements += 1
            if status in ("post_unknown", outcome) and seconds is not None and receipt.binding and input_key:
                # Count non-overlapping, identical commands once. A later zero
                # exit does not establish either the cause or a business fix.
                key = receipt.binding, input_key
                if outcome == "failed":
                    failed[key] = (operation, receipt)
                elif key in failed:
                    previous, prior = failed.pop(key)
                    if prior.post_seq < receipt.pre_seq and prior.end <= receipt.start:
                        later_success.append({"failure": previous[:16], "success": operation[:16]})
        if seconds is not None and seconds >= 60:
            long.append({"operation": operation[:16], "pre_to_post_ms": round(seconds * 1000),
                         "duration_ms": duration, "hook": status, "native": outcome, "exit_code": code})
    return {"by_hook": dict(by_hook), "by_native": dict(by_native),
            "resolved_post_unknown": dict(resolved), "disagreements": disagreements,
            "native_terminal_without_post": dict(terminal_without_post),
            "native_failure_examples": failures[-10:],
            "later_same_command_successes": len(later_success), "same_command_examples": later_success[:10],
            "without_native": without_native.total(), "without_native_by_hook": dict(without_native),
            "unmatched_native": unmatched_native.total(), "unmatched_native_by_cwd": dict(unmatched_native),
            "long_interval_count": len(long),
            "long_intervals": sorted(long, key=lambda x: -x["pre_to_post_ms"])[:10]}


def command_report(home, workspace, conversation, turn, cli):
    """An operator diagnostic, never a substitute Post or automatic review input."""
    if (not workspace or not Path(workspace).is_absolute() or not Path(workspace).is_dir()
            or not all(isinstance(key, str) and 0 < len(key) <= 250 and key.strip() == key
                       for key in (conversation, turn))):
        raise ContractError("select an absolute workspace, Codex conversation and turn")
    workspace = Path(workspace).resolve(strict=True)
    # Never run the host for an unrelated thread, and never pin a WAL snapshot
    # while waiting for it. Check ownership again when the host returns.
    owner, _ = _snapshot(home, workspace, conversation, turn)
    native, limited = with_app_server(cli, workspace,
        lambda rpc: command_items(rpc, workspace, conversation, turn))
    current, calls = _snapshot(home, workspace, conversation, turn)
    if owner != current:
        raise ContractError("Codex project or account changed during the report")
    results = _compare(calls, native)
    partial = (limited or results["without_native"] or results["unmatched_native"] or results["disagreements"]
               or results["by_native"].get("ambiguous") or results["by_native"].get("unknown")
               or results["by_hook"].get("missing_post_unknown")
               or results["by_hook"].get("unlinked")
               or results["by_hook"].get("conflict"))
    return {"status": "partial" if partial else "ok", "read_only": True, "project_id": owner[0],
            "event_sample_limit": _EVENT_LIMIT, "items_truncated": limited, **results}
