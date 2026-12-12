"""Explicit, single-Stop repair of proven Codex deliveries. Never call a reviewer."""
from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import time

from .admin_handoff import review_input_lock
from .phase_dispatched import verify_delivery
from .phase_review import scope, seal_phase
from .phase_turns import observe_stop
from .runtime import ContractError, Runtime, digest
from .workspace_links import open_workspace_link_view, workspace_project


_LIMIT = 32


def _source(runtime, phase):
    """Only unattached, complete receipts. Never repurpose an existing evidence link."""
    project, chat, db = phase["project"], phase["conversation"], runtime.db
    if (runtime.host != "codex" or not runtime.owns_conversation(chat)
            or phase["host_scope"] != runtime._session_scope()
            or phase["session_epoch"] != runtime.session_epoch()
            or phase["governance_epoch"] != runtime.host_epoch()
            or db.execute("SELECT 1 FROM phase_seal_requests WHERE phase_id=?", (phase["id"],)).fetchone()):
        return None
    # Search a bounded suffix, not the next arbitrary Stop of the chat. An
    # intervening prompt, transition or second Stop makes ownership ambiguous.
    events = db.execute("SELECT id,type,agent,created FROM events INDEXED BY events_scope "
        "WHERE project=? AND conversation=? AND created>=? ORDER BY created,rowid LIMIT 66",
        (project, chat, phase["created"])).fetchall()
    stop_id = None
    for event in events:
        if event["agent"] is not None:
            continue
        if event["type"] in ("UserPromptSubmit", "SessionStart", "Interrupt", "TaskUpdate"):
            if event["type"] == "TaskUpdate" and event["created"] == phase["created"] and not stop_id:
                continue
            break
        if event["type"] == "Stop":
            if stop_id is not None:
                return None
            stop_id = event["id"]
    if not stop_id:
        return None
    stop = db.execute("SELECT e.id,e.payload,e.created,e.capture_digest FROM events e WHERE e.id=? "
        "AND e.project=? AND e.conversation=? AND e.task_id IS NULL AND e.task_revision IS NULL "
        "AND e.task_write_version IS NULL AND e.execution_epoch IS NULL AND e.task_status IS NULL "
        "AND e.assignment_id IS NULL AND e.operation IS NULL "
        "AND NOT EXISTS(SELECT 1 FROM problem_events pe WHERE pe.event=e.id) "
        "AND NOT EXISTS(SELECT 1 FROM work_memories w WHERE w.project=e.project AND w.event_id=e.id) "
        "AND NOT EXISTS(SELECT 1 FROM work_capture_pending w WHERE w.project=e.project AND w.event_id=e.id)",
        (stop_id, project, chat)).fetchone()
    if not stop:
        return None
    # A later display may have replaced a candidate's earlier exposure. A
    # missing snapshot cannot prove which unpublished claims influenced Stop.
    if db.execute("SELECT 1 FROM candidate_reference_lineage WHERE project=? AND event_id=? LIMIT 1",
                  (project, stop_id)).fetchone() or db.execute(
            "SELECT 1 FROM candidate_reference_exposures WHERE project=? AND conversation=? AND agent='' "
            "AND host_epoch=? AND updated>? LIMIT 1", (project, chat, phase["session_epoch"], stop["created"])).fetchone():
        return None
    try:
        payload = json.loads(stop["payload"])
    except (TypeError, ValueError, RecursionError):
        return None
    if not isinstance(payload, dict) or payload.get("proven_public_response_event"):
        return None
    turn = payload.get("turn_id")
    pre = verify_delivery(db, phase, turn, stop_id=stop_id)
    if not pre:
        return None
    plan_id = digest(["codex-stop-v1", project, chat, phase["host_scope"], phase["id"], phase["task_id"],
                      phase["task_revision"], phase["delivery_version"], phase["session_epoch"],
                      phase["governance_epoch"], pre, stop_id, stop["created"], stop["capture_digest"],
                      digest(stop["payload"])])
    return {"plan_id": plan_id, "stop_id": stop_id, "turn": turn, "pre": pre, "stop_time": stop["created"]}


def preview(runtime, project, *, conversation=None, phase_id=None):
    if runtime.host != "codex" or scope(runtime, project) is None:
        raise ContractError("recovery requires Codex stage review in the selected project")
    params = [project, runtime._session_scope(), runtime.session_epoch(), runtime.host_epoch()]
    query = ("SELECT * FROM review_phases WHERE project=? AND host_scope=? AND session_epoch=? "
             "AND governance_epoch=? AND state='awaiting_stop' AND event_id IS NULL ")
    if conversation is not None:
        query += "AND conversation=? "
        params.append(runtime.host_conversation(conversation))
    if phase_id is not None:
        query += "AND id=? "
        params.append(phase_id)
    rows = runtime.db.execute(query + "ORDER BY created DESC,rowid DESC LIMIT ?", (*params, _LIMIT + 1)).fetchall()
    items = []
    for row in rows[:_LIMIT]:
        proof = _source(runtime, row)
        item = {"phase_id": row["id"], "task_id": row["task_id"], "delivery_version": row["delivery_version"],
                "created": row["created"], "eligible": bool(proof)}
        if proof:
            item.update(plan_id=proof["plan_id"], stop_time=proof["stop_time"])
        else:
            item["reason"] = "no_unique_verified_receipt"
        items.append(item)
    return {"status": "ok", "project_id": project, "read_only": True, "truncated": len(rows) > _LIMIT,
            "items": items, "eligible": sum(item["eligible"] for item in items),
            "later_review_may_use_quota": True}


def repair(runtime, workspace, project, phase_id, plan_id, *, confirm=False):
    from .candidate_references import record_possible_influence

    if not confirm or not phase_id or not plan_id or runtime.host != "codex":
        raise ContractError("phase recovery requires the exact Codex preview and --confirm")
    with review_input_lock(runtime.home, project), runtime.transaction():
        if workspace_project(runtime, workspace) != project or scope(runtime, project) is None:
            raise ContractError("review scope changed")
        db = runtime.db
        phase = db.execute("SELECT * FROM review_phases WHERE project=? AND id=? AND state='awaiting_stop' "
                           "AND event_id IS NULL", (project, phase_id)).fetchone()
        proof = _source(runtime, phase) if phase else None
        if not proof or proof["plan_id"] != plan_id:
            raise ContractError("receipt no longer matches, refresh phase-recovery-plan")
        task = runtime.task_snapshot(project, phase["task_id"], phase["task_revision"], phase["delivery_version"])
        if not task or task["status"] != "delivered" or task["conversation"] != phase["conversation"]:
            raise ContractError("original delivery unavailable")
        # Bind only the five previously empty metadata fields. Preserve the
        # original timestamp, payload, capture hashes, outcomes and event ID.
        stop_id = proof["stop_id"]
        updated = db.execute("UPDATE events SET task_id=?,task_revision=?,task_write_version=?,execution_epoch=?,"
            "task_status='delivered' WHERE project=? AND id=? AND task_id IS NULL AND outcome='reported'",
            (task["id"], task["revision"], phase["delivery_version"], task["execution_epoch"], project, stop_id))
        if updated.rowcount != 1:
            raise ContractError("receipt changed")
        observe_stop(runtime, project, phase["conversation"], stop_id, proof["turn"], (phase_id, proof["pre"]))
        record_possible_influence(runtime, project, stop_id)
        if not seal_phase(runtime, project, phase, stop_id) or not db.execute(
                "SELECT 1 FROM problem_events pe JOIN problems p ON p.id=pe.problem "
                "WHERE pe.event=? AND p.project=? AND p.conversation=? AND p.task_id=? AND p.task_revision=? "
                "LIMIT 1", (stop_id, project, phase["conversation"], task["id"], task["revision"])).fetchone():
            raise ContractError("could not seal the proven delivery")
        runtime._event(project, phase["conversation"], "PhaseReceiptRepaired",
                       {"phase_id": phase_id, "stop_id": stop_id, "pre_id": proof["pre"], "plan_id": plan_id},
                       task_id=task["id"], task_revision=task["revision"], task_write_version=phase["delivery_version"],
                       execution_epoch=task["execution_epoch"], task_status="delivered", outcome="reported")
        return {"status": "sealed", "phase_id": phase_id, "project_id": project, "later_review_may_use_quota": True}


def repair_command(args):
    applying = args.command == "phase-recovery-apply"
    if (args.host != "codex" or not args.workspace or not Path(args.workspace).is_absolute()
            or not Path(args.workspace).is_dir() or (applying and not args.confirm)):
        raise ContractError("select a registered absolute Codex workspace and confirm any repair")
    host = {"host": args.host, "host_instance": args.host_instance}
    with open_workspace_link_view(args.home, **host) as view:
        deadline = time.monotonic() + 2.5
        view.db.set_progress_handler(lambda: time.monotonic() >= deadline, 2000)
        view.db.execute("BEGIN")
        project = workspace_project(view, args.workspace)
        result = preview(view, project, conversation=getattr(args, "conversation", None), phase_id=args.phase_id)
        if not applying:
            return result
        if not result["eligible"] or result["items"][0]["plan_id"] != args.plan_id:
            raise ContractError("select one eligible phase from the current preview")
    with closing(Runtime(args.home, **host)) as runtime:
        return repair(runtime, args.workspace, project, args.phase_id, args.plan_id, confirm=True)
