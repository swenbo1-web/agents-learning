"""Frozen task-delivery batches. Capture, frequency and model spending are separate."""
from __future__ import annotations

import json
import time

from .review_evidence import available_event_sql

DEFAULT_POLICY = {"mode": "legacy", "every_phases": 1, "max_wait_seconds": 0, "max_input_tokens": 40000,
                  "max_output_tokens": 4000, "daily_tokens": 1000000}
PHASE_PREFIX = (
    "本次是阶段集中审核。items各自属于独立任务和来源，不得互相借用成功证据。"
    "逐项返回一个结果，保持problem_id和problem_revision；每项可提出最多5条独立候选。"
    "公开项目事实保留reported；流水不强行提炼知识。重复返回skip，缺证返回needs_evidence。"
    "不得以新条目绕过已有知识反例、撤销或修订。只审核可见范围，未覆盖材料仍待后续。\n"
    "phase_tool_context仅说明有界选择相关工具观察，不是完整工具审计或结论验证；只引用实际events，"
    "unknown/call_completed不能写成tool_success，未纳入工具不等于没有其他证据。"
    "批次外层candidate和proposal均为null；逐项候选可使用candidate单条，或candidate=null加candidates数组，不能同时使用。"
    "多候选统一使用proposal=null（兼容空目标publish）；需要update或attach时只返回单候选和明确目标。\n"
)


def response_schema():
    from copy import deepcopy
    from .admin import RESPONSE_SCHEMA, HISTORY_RESPONSE_SCHEMA
    result = deepcopy(RESPONSE_SCHEMA)
    # The aggregate is only a per-case envelope; accept() already requires
    # these fields to be null. Do not resend an unusable candidate/proposal
    # definition on every stage review. Keep each item's full contract below.
    result["properties"]["candidate"] = {"type": "null"}
    result["properties"]["proposal"] = {"type": "null"}
    item = deepcopy(HISTORY_RESPONSE_SCHEMA)
    item["properties"]["problem_id"] = {"type": "string", "minLength": 1}
    item["required"].append("problem_id")
    result["properties"]["items"] = {"type": "array", "minItems": 1, "maxItems": 8, "items": item}
    result["required"].append("items")
    return result


def install(runtime):
    from .phase_window import install as install_windows
    install_windows(runtime)
    # Shared by the tool failure/recovery lookup and each phase source scan.
    # Avoid scanning unrelated tasks and both link tables under the writer.
    runtime.db.execute("CREATE INDEX IF NOT EXISTS problems_task_scope "
                       "ON problems(project,conversation,task_id,task_revision)")
    runtime.db.execute("CREATE INDEX IF NOT EXISTS work_summary_problem ON work_summary_links(problem_id)")
    runtime.db.execute("CREATE INDEX IF NOT EXISTS deliveries_problem ON deliveries(problem_id)")
    runtime.db.execute("CREATE TABLE IF NOT EXISTS phase_review_policies("
        "project TEXT NOT NULL,host_scope TEXT NOT NULL,version INTEGER NOT NULL,body TEXT NOT NULL,"
        "updated REAL NOT NULL,PRIMARY KEY(project,host_scope))")
    runtime.db.execute("CREATE TABLE IF NOT EXISTS review_phases("
        "id TEXT PRIMARY KEY,project TEXT NOT NULL,host_scope TEXT NOT NULL,conversation TEXT NOT NULL,"
        "task_id TEXT NOT NULL,task_revision INTEGER NOT NULL,delivery_version INTEGER NOT NULL,"
        "start_time REAL NOT NULL,session_epoch INTEGER NOT NULL,governance_epoch INTEGER NOT NULL,"
        "state TEXT NOT NULL,event_id TEXT,created REAL NOT NULL,omitted_sources INTEGER NOT NULL DEFAULT 0,"
        "UNIQUE(project,host_scope,task_id,delivery_version))")
    runtime.db.execute("CREATE INDEX IF NOT EXISTS review_phase_queue ON review_phases(project,host_scope,state,created)")
    if "omitted_sources" not in {row[1] for row in runtime.db.execute("PRAGMA table_info(review_phases)")}:
        runtime.db.execute("ALTER TABLE review_phases ADD COLUMN omitted_sources INTEGER NOT NULL DEFAULT 0")
    runtime.db.execute("CREATE TABLE IF NOT EXISTS phase_review_batches("
        "project TEXT NOT NULL,problem_id TEXT PRIMARY KEY,host_scope TEXT NOT NULL,"
        "session_epoch INTEGER NOT NULL,governance_epoch INTEGER NOT NULL,policy_version INTEGER NOT NULL,"
        "phase_ids TEXT NOT NULL,packet TEXT NOT NULL,state TEXT NOT NULL,created REAL NOT NULL,result TEXT)")
    runtime.db.execute("CREATE TABLE IF NOT EXISTS phase_review_members("
        "project TEXT NOT NULL,batch_id TEXT NOT NULL,problem_id TEXT NOT NULL,revision INTEGER NOT NULL,"
        "evidence_signature TEXT NOT NULL,state TEXT NOT NULL,context_signature TEXT NOT NULL,PRIMARY KEY(batch_id,problem_id))")
    if "context_signature" not in {row[1] for row in runtime.db.execute("PRAGMA table_info(phase_review_members)")}:
        runtime.db.execute("ALTER TABLE phase_review_members ADD COLUMN context_signature TEXT NOT NULL DEFAULT ''")
    runtime.db.execute("CREATE INDEX IF NOT EXISTS phase_review_queue ON phase_review_batches(project,host_scope,state)")
    runtime.db.execute("CREATE INDEX IF NOT EXISTS phase_member_evidence ON phase_review_members(project,evidence_signature)")
    runtime.db.execute("CREATE TABLE IF NOT EXISTS phase_scan_progress(phase_id TEXT PRIMARY KEY,"
        "signature TEXT NOT NULL,cursor TEXT,deferred INTEGER NOT NULL DEFAULT 0,exhausted INTEGER NOT NULL DEFAULT 0)")
    if "last_checked" not in {row[1] for row in runtime.db.execute("PRAGMA table_info(phase_scan_progress)")}:
        runtime.db.execute("ALTER TABLE phase_scan_progress ADD COLUMN last_checked REAL NOT NULL DEFAULT 0")
    from .phase_source_changes import install as install_source_changes
    from .phase_seal_recovery import install as install_seal_recovery
    from .phase_turns import install as install_turns
    install_source_changes(runtime)
    install_seal_recovery(runtime)
    install_turns(runtime)


def policy(runtime, project):
    exists = runtime.db.execute("SELECT 1 FROM sqlite_master WHERE name='phase_review_policies'").fetchone()
    row = runtime.db.execute("SELECT * FROM phase_review_policies WHERE project=? AND host_scope=?",
                            (project, runtime._session_scope())).fetchone() if exists else None
    result = {**DEFAULT_POLICY, **(json.loads(row["body"]) if row else {}),
              "version": row["version"] if row else 0, "configured": bool(row)}
    if runtime.db.execute("SELECT 1 FROM sqlite_master WHERE name='admin_project_budget_policies'").fetchone():
        budget = runtime.db.execute("SELECT body FROM admin_project_budget_policies WHERE project=?", (project,)).fetchone()
        maximum = json.loads(budget[0]).get("max_reported_tokens_per_day") if budget else None
        if maximum is not None:
            result["daily_tokens"] = maximum
    return result


def configure(runtime, project, values, expected_version):
    from .runtime import ContractError, encode
    if not runtime.db.in_transaction:
        with runtime.transaction():
            return configure(runtime, project, values, expected_version)
    if not isinstance(values, dict) or set(values) - set(DEFAULT_POLICY):
        raise ContractError("invalid phase review settings")
    current = policy(runtime, project)
    if type(expected_version) is not int or current["version"] != expected_version:
        raise ContractError("phase review settings changed; refresh before saving")
    merged = {**{key: current[key] for key in DEFAULT_POLICY}, **values}
    if merged["mode"] not in {"legacy", "phase"}:
        raise ContractError("invalid phase review mode")
    for key, low, high in (("every_phases", 1, 20), ("max_wait_seconds", 0, 86400), ("max_input_tokens", 16000, 1000000),
                           ("max_output_tokens", 256, 40000), ("daily_tokens", 0, 1000000000)):
        if type(merged[key]) is not int or not low <= merged[key] <= high:
            raise ContractError("invalid phase review " + key)
    if current["configured"] and all(merged[key] == current[key] for key in DEFAULT_POLICY):
        return current
    if runtime.db.execute("SELECT 1 FROM admin_calls WHERE project=? AND state IN ('reserved','launch_intent','started')",
                          (project,)).fetchone():
        raise ContractError("wait for the current administrator call before changing phase settings")
    runtime.db.execute("INSERT INTO phase_review_policies VALUES(?,?,?,?,?) ON CONFLICT(project,host_scope) "
        "DO UPDATE SET version=excluded.version,body=excluded.body,updated=excluded.updated",
        (project, runtime._session_scope(), current["version"] + 1, encode(merged), time.time()))
    if merged["mode"] == "phase" and current["mode"] != "phase":
        from .phase_window import activate
        activate(runtime, project)
    if merged["mode"] == "phase":
        from .admin_usage import configure_project_budget, project_budget_policy
        configure_project_budget(runtime, project, {"max_reported_tokens_per_day": merged["daily_tokens"]},
                                 expected_version=project_budget_policy(runtime, project)["version"])
    for row in runtime.db.execute("SELECT problem_id,phase_ids FROM phase_review_batches b WHERE project=? "
        "AND host_scope=? AND state IN ('pending','executor_waiting') AND NOT EXISTS(SELECT 1 FROM admin_calls a WHERE a.problem=b.problem_id "
        "AND a.state NOT IN ('not_started','deduplicated'))", (project, runtime._session_scope())).fetchall():
        runtime.db.execute("UPDATE phase_review_batches SET state='cancelled' WHERE problem_id=?", (row[0],))
        runtime.db.execute("UPDATE problems SET status='superseded' WHERE id=?", (row[0],))
        for identity in json.loads(row[1]):
            runtime.db.execute("UPDATE review_phases SET state='sealed' WHERE id=? AND state='queued'", (identity,))
    return policy(runtime, project)


def scope(runtime, project):
    return runtime._session_scope() if policy(runtime, project)["mode"] == "phase" else None


def instruction(packet):
    from .review_packet import review_instruction
    return PHASE_PREFIX + review_instruction(packet)


def batch_packet(parent, phase_ids, items, executor_conversation, item_max_chars, *, omitted=(), reused=(),
                 prior_deferred=0, continuation=False, omitted_sources=0, complete=False):
    """One envelope for selection, optional-tool preview and final admission."""
    return {"problem": parent, "task": None, "events": [], "related_knowledge": [],
            "related_candidates": [], "purpose": "phase_review", "executor_conversation": executor_conversation,
            "item_max_chars": item_max_chars, "phase_ids": list(phase_ids), "items": list(items),
            "incomplete": False, "evidence_truncated": False,
            "omitted_problem_ids": list(omitted)[:32], "reused_problem_ids": list(reused)[:32],
            "omitted_problem_count": len(omitted) + prior_deferred, "reused_problem_count": len(reused),
            "case_scan_continuation": bool(continuation), "omitted_source_count": omitted_sources,
            "coverage_complete": bool(complete)}


def item_char_budget(maximum, empty_batch):
    """Review-packet limits include its own rules; subtract only the outer increment."""
    from .review_packet import review_instruction
    from .runtime import encode
    rules = len(review_instruction({})) - len(encode({}))
    outer = len(instruction(empty_batch)) - rules
    return max(1000, min(maximum, maximum - outer))


def retry(runtime, project, problem_id):
    """Only the explicit retry entry may reopen an unresolved frozen batch."""
    from .runtime import ContractError
    row = runtime.db.execute("SELECT * FROM phase_review_batches WHERE project=? AND problem_id=?",
                             (project, problem_id)).fetchone()
    if not row:
        return
    cfg = policy(runtime, project)
    if (row["host_scope"] != runtime._session_scope() or row["session_epoch"] != runtime.session_epoch()
            or row["governance_epoch"] != runtime.host_epoch() or row["policy_version"] != cfg["version"]
            or cfg["mode"] != "phase" or row["state"] not in {"pending", "blocked"}):
        raise ContractError("phase retry context changed; original unknown result is retained")
    runtime.db.execute("UPDATE phase_review_batches SET state='pending' WHERE problem_id=?", (problem_id,))


def arm(runtime, project, conversation, previous, task, *, result_only=False):
    """Only an actual active -> delivered transition creates a phase, never a fence."""
    from .runtime import digest
    deliver = (previous and previous["status"] == "active" and task["status"] == "delivered"
               and previous["id"] == task["id"])
    correct = (result_only and previous and previous["status"] == task["status"] == "delivered"
               and (previous["id"], previous["revision"]) == (task["id"], task["revision"]))
    if not (deliver or correct) or scope(runtime, project) is None:
        return
    from .phase_turns import live_turn, pin
    turn = live_turn(runtime, project, conversation)
    if correct:
        # Before its first Stop, a result correction still belongs to this
        # logical delivery. Keep its identity/window and follow the new write.
        # An observed Stop, recovery request or frozen packet pins the original
        # version even if local sealing has not finished yet.
        runtime.db.execute("UPDATE review_phases AS p SET delivery_version=? WHERE project=? AND host_scope=? "
            "AND conversation=? AND task_id=? AND task_revision=? AND delivery_version=? "
            "AND session_epoch=? AND governance_epoch=? AND state='awaiting_stop' AND event_id IS NULL "
            "AND NOT EXISTS(SELECT 1 FROM phase_delivery_turns t WHERE t.phase_id=p.id AND t.prompt_event IS NOT ?) "
            "AND NOT EXISTS(SELECT 1 FROM phase_seal_requests q WHERE q.phase_id=p.id) "
            "AND NOT EXISTS(SELECT 1 FROM events e WHERE e.project=p.project AND e.conversation=p.conversation "
            "AND e.task_id=p.task_id AND e.task_revision=p.task_revision AND e.task_write_version=p.delivery_version "
            "AND e.type='Stop' AND e.agent IS NULL AND " + available_event_sql("e") + ") "
            "AND NOT EXISTS(SELECT 1 FROM phase_review_batches b,json_each(b.phase_ids) member "
            "WHERE b.project=p.project AND b.host_scope=p.host_scope AND member.value=p.id)",
            (task["write_version"], project, runtime._session_scope(), conversation, task["id"], task["revision"],
             previous["write_version"], runtime.session_epoch(), runtime.host_epoch(), turn["prompt_event"] if turn else None))
        return
    from .phase_window import start_time
    start = start_time(runtime, project, conversation, task)
    phase_id = digest([project, runtime._session_scope(), task["id"], task["write_version"]])[:32]
    runtime.db.execute("INSERT OR IGNORE INTO review_phases VALUES(?,?,?,?,?,?,?,?,?,?,'awaiting_stop',NULL,?,0)",
        (phase_id, project,
         runtime._session_scope(), conversation, task["id"], task["revision"], task["write_version"],
         start, runtime.session_epoch(), runtime.host_epoch(), time.time()))
    pin(runtime, phase_id, turn)


def seal(runtime, project, conversation, event_id, *, defer_prepare=False):
    if scope(runtime, project) is None:
        return
    stop = runtime.db.execute("SELECT task_id,task_revision,task_write_version FROM events e WHERE project=? AND id=? "
        "AND conversation=? AND type='Stop' AND agent IS NULL AND task_status='delivered' AND " + available_event_sql("e"),
        (project, event_id, conversation)).fetchone()
    if not stop:
        return
    row = runtime.db.execute("SELECT * FROM review_phases WHERE project=? AND host_scope=? AND conversation=? "
        "AND task_id=? AND task_revision=? AND delivery_version=? AND state='awaiting_stop' AND session_epoch=? AND governance_epoch=?",
        (project, runtime._session_scope(), conversation, *tuple(stop), runtime.session_epoch(), runtime.host_epoch())).fetchone()
    if not row:
        return
    from .phase_seal_recovery import pinned_event, complete
    event_id = pinned_event(runtime, project, row["id"], event_id)
    capture = runtime.db.execute("SELECT workspace,capture FROM phase_seal_requests WHERE project=? AND phase_id=? "
                                "AND event_id=?", (project, row["id"], event_id)).fetchone()
    if capture:
        from .work_recovery import restore
        restored = restore(runtime, project, event_id, capture["workspace"], raw=json.loads(capture["capture"]))
        if restored["status"] == "deferred":
            return
    if seal_phase(runtime, project, row, event_id):
        complete(runtime, project, row["id"], event_id)
        if not defer_prepare:
            prepare(runtime, project)


def seal_phase(runtime, project, phase, event_id):
    """Seal one fixed original task/Stop, without recursively preparing work."""
    row = runtime.db.execute("SELECT * FROM review_phases WHERE project=? AND id=?",
                             (project, phase["id"])).fetchone()
    from .phase_turns import matches_receipt
    if (not row or row["state"] != "awaiting_stop" or row["host_scope"] != runtime._session_scope()
            or not matches_receipt(runtime, row["id"], event_id)
            or row["session_epoch"] != runtime.session_epoch() or row["governance_epoch"] != runtime.host_epoch()):
        return False
    task = runtime.task_snapshot(project, row["task_id"], row["task_revision"], row["delivery_version"])
    stop = runtime.db.execute("SELECT * FROM events e WHERE project=? AND id=? AND " + available_event_sql("e"),
                              (project, event_id)).fetchone()
    if (not task or task["status"] != "delivered" or not stop or stop["type"] != "Stop" or stop["agent"]
            or stop["task_status"] != "delivered"
            or (stop["conversation"], stop["task_id"], stop["task_revision"], stop["task_write_version"])
               != (row["conversation"], row["task_id"], row["task_revision"], row["delivery_version"])
            or stop["created"] < row["start_time"]):
        return False
    if runtime.host == "antigravity":
        from .antigravity_stop_diagnostics import accepts_public_stop
        if not accepts_public_stop(runtime, project, event_id):
            return False
    from .work_summaries import _PUBLIC_PREVIEW_FILTER
    from .phase_window import event_bounds
    first_write, first_sequence = event_bounds(runtime, project, row)
    stop_sequence = runtime.db.execute("SELECT rowid FROM events WHERE project=? AND id=?",
                                       (project, stop["id"])).fetchone()[0]
    # Segments are captured AFTER their parent Stop. Use the original message
    # timestamp and prefer complete segments to the duplicated/truncated preview.
    sources = (" FROM events e LEFT JOIN work_memories m ON m.project=e.project AND m.event_id=e.id "
        "LEFT JOIN events origin ON e.type='PublicMessageSegment' AND origin.project=e.project "
        "AND origin.id=json_extract(e.payload,'$.public_message_id') "
        "WHERE e.project=? AND e.conversation=? AND e.task_id=? AND e.task_revision=? AND e.agent IS NULL "
        "AND COALESCE(origin.created,e.created)>=? AND COALESCE(origin.created,e.created)<=? "
        "AND COALESCE(origin.rowid,e.rowid)>? AND COALESCE(origin.rowid,e.rowid)<=? "
        "AND e.task_write_version>=? AND e.task_write_version<=? "
        "AND e.type IN ('UserPromptSubmit','PhaseRequestContext','PublicMessageSegment','Stop') AND "
        + available_event_sql("e") + " " + _PUBLIC_PREVIEW_FILTER)
    params = (project, row["conversation"], task["id"], task["revision"], row["start_time"], stop["created"],
              first_sequence, stop_sequence, first_write, row["delivery_version"])
    from .phase_delivery_groups import chunk_sources, _FIELDS
    fields = ",".join("e." + key for key in _FIELDS)
    source_limit = 2000
    refs = runtime.db.execute("SELECT " + fields + ",length(e.payload) AS chars,"
        "CASE WHEN e.type='PublicMessageSegment' THEN substr(e.payload,1,6001) END public_payload,"
        "(SELECT conflict FROM operations WHERE project=e.project AND id=e.operation) operation_conflict,"
        "(SELECT decision FROM operations WHERE project=e.project AND id=e.operation) operation_decision" + sources +
        " ORDER BY COALESCE(origin.created,e.created),e.created,e.rowid LIMIT ?", (*params, source_limit)).fetchall()
    chunks = chunk_sources(runtime, project, task, refs)
    cases = []
    for index, chunk in enumerate(chunks):
        problem = runtime._problem(project, row["conversation"], "阶段公开记录：" + task["goal"][:240] + " [" + row["id"] + "] part " + str(index),
                         "mixed", chunk, task_binding=task)
        cases.append((problem, chunk))
    from .phase_tool_evidence import attach as attach_tool_context
    attach_tool_context(runtime, project, row, task, stop, cases)
    # A short page already contains every matching source in this transaction.
    total = len(refs)
    if total == source_limit:
        total = runtime.db.execute("SELECT COUNT(*)" + sources, params).fetchone()[0]
    runtime.db.execute("UPDATE review_phases SET state='sealed',event_id=?,omitted_sources=? WHERE id=?",
                       (event_id, max(0, total-len(refs)), row["id"]))
    return True


def protected_backlog(runtime, project):
    """Current protected stage work, separate from the queue's admission state.

    Reads only the configured host/current boundary. Accepted or explicitly
    retryable attempts no longer count as protected, even before prepare() has
    refreshed their disposable batch state. This projection grants no retry.
    """
    empty = {"batches": 0, "phases": 0}
    if scope(runtime, project) is None:
        return empty
    if not runtime.db.execute("SELECT 1 FROM sqlite_master WHERE name='phase_review_batches'").fetchone():
        return empty
    current = (project, runtime._session_scope(), runtime.session_epoch(), runtime.host_epoch())
    protected = ("b.project=? AND b.host_scope=? AND b.session_epoch=? AND b.governance_epoch=? "
        "AND b.state='blocked' AND EXISTS(SELECT 1 FROM admin_calls a JOIN problems problem "
        "ON problem.project=a.project AND problem.id=a.problem AND problem.revision=a.revision "
        "WHERE a.project=b.project AND a.problem=b.problem_id AND a.retry_allowed=0 "
        "AND a.state IN ('failed','timeout_unknown','account_changed_unknown','orphaned_unknown') "
        "AND NOT EXISTS(SELECT 1 FROM review_receipts r WHERE r.project=a.project AND r.call_id=a.id))")
    row = runtime.db.execute("WITH protected AS (SELECT b.phase_ids FROM phase_review_batches b WHERE "
        + protected + "), members AS (SELECT DISTINCT ids.value AS id FROM protected b,"
        "json_each(CASE WHEN json_valid(b.phase_ids) THEN b.phase_ids ELSE '[]' END) ids) "
        "SELECT (SELECT COUNT(*) FROM protected) AS batches,(SELECT COUNT(*) FROM members m "
        "JOIN review_phases p ON p.id=m.id WHERE p.project=? AND p.host_scope=? "
        "AND p.session_epoch=? AND p.governance_epoch=? AND p.state='queued') AS phases",
        (*current, *current)).fetchone()
    return {"batches": row["batches"], "phases": row["phases"]}


def delivery_registration(runtime, project):
    """Explain the latest observed complete public reply without making a stage.

    The global rowid tail is deliberately bounded before filtering by project,
    host and epoch. A quiet project may be unobserved; old or partial replies
    cannot supply a fresh diagnosis. No public text is returned to the caller.
    """
    from .public_observations import observed_public
    result = {"state": "unobserved", "reason": "not_observed", "observed_at": None}
    if scope(runtime, project) is None:
        return result
    rows = runtime.db.execute("SELECT id,conversation,task_id,task_revision,task_write_version,task_status,created,"
        "length(payload) AS chars,CASE WHEN json_valid(payload) THEN json_extract(payload,'$.host_epoch') END epoch,"
        "CASE WHEN json_valid(payload) THEN json_type(payload,'$.host_epoch') END epoch_type "
        "FROM (SELECT id,project,conversation,agent,type,task_id,task_revision,task_write_version,task_status,created,payload,outcome "
        "FROM events ORDER BY rowid DESC LIMIT 128) e WHERE project=? AND type='Stop' AND agent IS NULL AND "
        + available_event_sql("e") + " ORDER BY created DESC", (project,)).fetchall()
    for row in rows:
        if (not runtime.owns_conversation(row["conversation"]) or row["epoch_type"] != "integer"
                or row["epoch"] != runtime.session_epoch()):
            continue
        if not 0 < row["chars"] <= 131072:
            return {**result, "reason": "public_reply_unverified", "observed_at": row["created"]}
        saved = runtime.db.execute("SELECT payload FROM events WHERE project=? AND id=?",
                                   (project, row["id"])).fetchone()
        try:
            payload = json.loads(saved[0])
        except (ValueError, TypeError):
            return {**result, "reason": "public_reply_unverified", "observed_at": row["created"]}
        if not observed_public("Stop", payload, require_complete=True):
            return {**result, "reason": "public_reply_unverified", "observed_at": row["created"]}
        result.update(state="not_registered", observed_at=row["created"])
        if row["task_id"] is None:
            return {**result, "reason": "task_missing"}
        if type(row["task_write_version"]) is not int:
            return {**result, "state": "unobserved", "reason": "task_snapshot_unavailable"}
        task = runtime.task_snapshot(project, row["task_id"], row["task_revision"], row["task_write_version"])
        if not task or task["status"] != row["task_status"]:
            return {**result, "state": "unobserved", "reason": "task_snapshot_unavailable"}
        if task["status"] != "delivered":
            return {**result, "reason": "task_not_delivered"}
        phase = runtime.db.execute("SELECT event_id,state FROM review_phases WHERE project=? AND host_scope=? "
            "AND session_epoch=? AND governance_epoch=? AND conversation=? AND task_id=? AND task_revision=? "
            "AND delivery_version=?", (project, runtime._session_scope(), runtime.session_epoch(), runtime.host_epoch(),
            row["conversation"], row["task_id"], row["task_revision"], row["task_write_version"])).fetchone()
        if phase is None:
            # Native stop fences may advance only the state write version.
            # An intervening resume/cancel/pause is a new delivery boundary;
            # its older stage cannot explain this reply as already registered.
            phase = runtime.db.execute("SELECT p.event_id,p.state FROM review_phases p WHERE p.project=? "
                "AND p.host_scope=? AND p.session_epoch=? AND p.governance_epoch=? AND p.conversation=? "
                "AND p.task_id=? AND p.task_revision=? AND p.delivery_version<? "
                "AND NOT EXISTS(SELECT 1 FROM task_states s WHERE s.project=p.project AND s.id=p.task_id "
                "AND s.revision=p.task_revision AND s.write_version>p.delivery_version AND s.write_version<=? "
                "AND s.status!='delivered') ORDER BY p.delivery_version DESC LIMIT 1",
                (project, runtime._session_scope(), runtime.session_epoch(), runtime.host_epoch(), row["conversation"],
                 row["task_id"], row["task_revision"], row["task_write_version"], row["task_write_version"])).fetchone()
        if phase and (phase["state"] == "awaiting_stop" or phase["event_id"] is None):
            return {**result, "state": "pending", "reason": "awaiting_capture_seal"}
        if phase and phase["event_id"] == row["id"]:
            return {**result, "state": "registered", "reason": "phase_registered"}
        return {**result, "reason": "delivery_already_registered" if phase else "delivery_not_registered"}
    return result


def status(runtime, project, *, include_health=True):
    from .phase_metrics import batch_metrics
    from .phase_boundary_diagnostics import delivery_boundary_diagnostics
    cfg = policy(runtime, project)
    exists = runtime.db.execute("SELECT 1 FROM sqlite_master WHERE name='review_phases'").fetchone()
    current = (project, runtime._session_scope(), runtime.session_epoch(), runtime.host_epoch())
    rows = runtime.db.execute("SELECT CASE state WHEN 'continuing' THEN 'partial' ELSE state END s,COUNT(*) n "
        "FROM review_phases WHERE project=? AND host_scope=? AND session_epoch=? AND governance_epoch=? GROUP BY s", current).fetchall() if exists else []
    old = runtime.db.execute("SELECT COUNT(*) FROM review_phases WHERE project=? AND host_scope=? "
        "AND (session_epoch!=? OR governance_epoch!=?)", current).fetchone()[0] if exists else 0
    source_limit = runtime.db.execute("SELECT COALESCE(SUM(omitted_sources),0) FROM review_phases WHERE project=? "
        "AND host_scope=? AND session_epoch=? AND governance_epoch=?", current).fetchone()[0] if exists else 0
    recent = runtime.db.execute("SELECT problem_id,state,substr(result,1,60001) FROM phase_review_batches WHERE project=? "
        "AND host_scope=? ORDER BY created DESC LIMIT 3", (project, runtime._session_scope())).fetchall() if exists else []
    blocked = runtime.db.execute("WITH members AS (SELECT DISTINCT ids.value AS id "
        "FROM phase_review_batches b,json_each(CASE WHEN json_valid(b.phase_ids) THEN b.phase_ids ELSE '[]' END) ids "
        "WHERE b.project=? AND b.host_scope=? AND b.session_epoch=? AND b.governance_epoch=? AND b.state='blocked') "
        "SELECT COUNT(*) FROM members m JOIN review_phases p ON p.id=m.id WHERE p.project=? AND p.host_scope=? "
        "AND p.session_epoch=? AND p.governance_epoch=? AND p.state='queued'", (*current, *current)).fetchone()[0] if exists else 0
    executor_waiting = runtime.db.execute("SELECT COUNT(*) FROM phase_review_batches WHERE project=? AND host_scope=? "
        "AND session_epoch=? AND governance_epoch=? AND state='executor_waiting'", current).fetchone()[0] if exists else 0
    seal_table = runtime.db.execute("SELECT 1 FROM sqlite_master WHERE name='phase_seal_requests'").fetchone()
    local_seal_pending = runtime.db.execute("SELECT COUNT(*) FROM phase_seal_requests q JOIN review_phases p "
        "ON p.id=q.phase_id AND p.project=q.project AND p.host_scope=q.host_scope "
        "AND p.session_epoch=q.session_epoch AND p.governance_epoch=q.governance_epoch "
        "JOIN events e ON e.project=q.project AND e.id=q.event_id "
        "WHERE q.project=? AND q.host_scope=? AND q.session_epoch=? AND q.governance_epoch=? "
        "AND p.state='awaiting_stop' AND " + available_event_sql("e"), current).fetchone()[0] if exists and seal_table else 0
    counts = {r[0]: r[1] for r in rows}
    return {"policy": cfg, "host_scope": runtime._session_scope(), "phases": counts,
            **({"protected_backlog": protected_backlog(runtime, project),
                "latest_delivery_registration": delivery_registration(runtime, project),
                "delivery_boundary_diagnostics": delivery_boundary_diagnostics(runtime, project)} if include_health else {}),
            "locally_deferred_phase_count": counts.get("routine_deferred", 0),
            "local_seal_pending_count": local_seal_pending,
            "executor_waiting_batch_count": executor_waiting,
            "blocked_phase_count": blocked, "waiting_phase_count": counts.get("sealed", 0) + max(0, counts.get("queued", 0) - blocked),
            "historical_boundary_phases": old, "source_scan_omitted": source_limit,
            "token_budget_is_estimated": True, "historical_imports_included": False,
            "recent_batches": [{"id": row[0], "state": row[1], "metrics": batch_metrics(runtime, project, row[0]),
                "coverage_complete": _result(row[2]).get("coverage_complete"),
                "items": [{"problem_id": item.get("problem_id"), "status": item.get("status"),
                    "reason": item.get("reason", "")[:250], "candidate_ids": item.get("candidate_ids")
                        or ([item["candidate_id"]] if item.get("candidate_id") else [])}
                    for item in _result(row[2]).get("items", [])[:8] if isinstance(item, dict)]} for row in recent]}


def _result(value):
    try:
        body = json.loads(value or "{}")
    except (ValueError, TypeError, RecursionError, OverflowError):
        return {}
    if not isinstance(body, dict) or not isinstance(body.get("items", []), list):
        return {}

    def identity(value):
        return value if isinstance(value, str) and 0 < len(value) <= 200 else None

    # This is a display projection, not recovery or acceptance of a decision.
    # A malformed historical row must not break the whole settings view or
    # leak arbitrary nested structures into its public response.
    items = []
    for raw in body.get("items", [])[:8]:
        if not isinstance(raw, dict):
            continue
        values = raw.get("candidate_ids")
        if not isinstance(values, list) or not values:
            values = [raw.get("candidate_id")]
        candidates = [value for value in values[:5] if identity(value)]
        reason, state = raw.get("reason"), raw.get("status")
        items.append({"problem_id": identity(raw.get("problem_id")),
                      "status": state if isinstance(state, str) and len(state) <= 80 else None,
                      "reason": reason[:250] if isinstance(reason, str) else "",
                      "candidate_ids": candidates})
    complete = body.get("coverage_complete")
    return {"coverage_complete": complete if type(complete) is bool else None, "items": items}


def source_conversation(runtime, project, problem_id, fallback):
    if not runtime.db.execute("SELECT 1 FROM sqlite_master WHERE name='phase_review_batches'").fetchone():
        return fallback
    row = runtime.db.execute("SELECT packet FROM phase_review_batches WHERE project=? AND problem_id=?",
                             (project, problem_id)).fetchone()
    return json.loads(row[0]).get("executor_conversation") if row else fallback


def _case_source(runtime, project, phase):
    from .phase_window import event_bounds
    stop = runtime.db.execute("SELECT created,rowid FROM events e WHERE project=? AND id=? AND "
        + available_event_sql("e"), (project, phase["event_id"])).fetchone()
    if stop is None:
        return " FROM problems p WHERE 0 ", ()
    first_write, first_sequence = event_bounds(runtime, project, phase)
    sql = (" FROM problems p WHERE p.project=? AND p.conversation=? AND p.task_id=? AND p.task_revision=? "
        "AND NOT EXISTS(SELECT 1 FROM work_summary_links w WHERE w.problem_id=p.id) "
        "AND NOT EXISTS(SELECT 1 FROM deliveries d WHERE d.problem_id=p.id) "
        "AND EXISTS(SELECT 1 FROM problem_events pe JOIN events e ON e.id=pe.event "
        "LEFT JOIN events origin ON e.type='PublicMessageSegment' AND origin.project=e.project "
        "AND origin.id=json_extract(e.payload,'$.public_message_id') WHERE pe.problem=p.id "
        "AND COALESCE(origin.created,e.created)>=? AND COALESCE(origin.created,e.created)<=? "
        "AND COALESCE(origin.rowid,e.rowid)>? AND COALESCE(origin.rowid,e.rowid)<=? "
        "AND e.task_write_version>=? AND e.task_write_version<=? AND " + available_event_sql("e") + ") ")
    return sql, (project, phase["conversation"], phase["task_id"], phase["task_revision"], phase["start_time"], stop[0],
                 first_sequence, stop[1], first_write, phase["delivery_version"])


def _batch_sources_invalidated(runtime, project, batch, frozen):
    if runtime.db.execute("SELECT 1 FROM json_each(?) ids CROSS JOIN review_phases p ON p.id=ids.value "
                          "CROSS JOIN events e ON e.project=p.project AND e.id=p.event_id "
                          "WHERE p.project=? AND NOT " + available_event_sql("e") + " LIMIT 1",
                          (batch["phase_ids"], project)).fetchone():
        return True
    from .review_evidence import invalidated_refs
    refs = {source["id"] for item in frozen["items"] for key in ("events", "missing_refs")
            for source in item.get(key, ()) if isinstance(source, dict) and isinstance(source.get("id"), str)}
    return invalidated_refs(runtime, project, sorted(refs))


def _scan_progress(runtime, project, phase, cfg, *, settings=None):
    from .runtime import digest, encode
    from .review_packet import PACKET_FORMAT
    from .admin_usage import RESERVATION_ESTIMATE_VERSION
    sql, args = _case_source(runtime, project, phase)
    # Review outcomes remove eligible rows, but do not move this source version.
    # Real source/context revisions and changed input settings restart a pass.
    facts = runtime.db.execute("SELECT COUNT(*),COALESCE(SUM(p.revision),0),"
        "COALESCE(SUM((SELECT revision FROM admin_case_epochs c WHERE c.project=p.project AND c.problem=p.id)),0)" + sql, args).fetchone()
    knowledge = runtime.db.execute("SELECT generation,source_epoch FROM projects WHERE id=?", (project,)).fetchone()
    candidates = runtime.db.execute("SELECT candidates FROM admin_queue_epochs WHERE project=?", (project,)).fetchone()
    if settings is None:
        settings = (runtime.admin_effective_config(project)["max_input_chars"], runtime.admin_policy(project)["policy_version"])
    signature = {"source": digest([list(facts), cfg["version"], *settings, PACKET_FORMAT, RESERVATION_ESTIMATE_VERSION]),
        "comparison": digest([list(knowledge) if knowledge else None, candidates[0] if candidates else 0])}
    row = runtime.db.execute("SELECT * FROM phase_scan_progress WHERE phase_id=?", (phase["id"],)).fetchone()
    try:
        previous = json.loads(row["signature"]) if row else None
    except (ValueError, TypeError):
        previous = None  # Legacy digest-only scan state is a disposable projection.
    changed = previous != signature
    source_changed = not isinstance(previous, dict) or previous.get("source") != signature["source"]
    # Comparison changes still need a fresh pass, but only after this bounded
    # traversal reaches its tail. Unrelated candidate/publication churn must
    # not restart the same first page forever. Keep the old comparison marker
    # until exhaustion so the next pass cannot forget its pending recheck.
    if source_changed or (changed and (row["exhausted"] or not row["cursor"])):
        runtime.db.execute("INSERT INTO phase_scan_progress(phase_id,signature,cursor,deferred,exhausted) "
            "VALUES(?,?,NULL,0,0) ON CONFLICT(phase_id) "
            "DO UPDATE SET signature=excluded.signature,cursor=NULL,deferred=0,exhausted=0", (phase["id"], encode(signature)))
        row = runtime.db.execute("SELECT * FROM phase_scan_progress WHERE phase_id=?", (phase["id"],)).fetchone()
    runtime.db.execute("UPDATE phase_scan_progress SET last_checked=? WHERE phase_id=?", (time.time(), phase["id"]))
    return dict(row), changed


def _batch_trigger(phases, cfg, routine_ids, now):
    """A bounded tail flush is opt-in and never wakes a routine-only group.

    This is evaluated only by an already-authorized scheduler invocation. It
    starts no timer, merges no executor identities and grants no retry rights.
    """
    if not any(phase["id"] not in routine_ids for phase in phases):
        return None
    fresh = [phase for phase in phases if phase["state"] in {"sealed", "routine_deferred"}]
    if len(fresh) >= cfg["every_phases"]:
        return "phase_count"
    maximum = cfg.get("max_wait_seconds", 0)
    if maximum and any(phase["id"] not in routine_ids
                       and now - (phase["ready_since"] if "ready_since" in phase.keys() else phase["created"])
                       >= maximum for phase in fresh):
        return "max_wait"
    if any(phase["state"] == "continuing" for phase in phases):
        return "continuation"
    return None


def _source_models_compatible(runtime, project, frozen):
    """A batch's representative cannot silently choose a model for a different root."""
    if runtime.admin_policy(project)["model_mode"] != "current":
        return True
    ids = frozen["phase_ids"]
    if not ids or len(ids) > 20:
        return False
    # Same boundary as resolve_admin_executor(current). Validate the other
    # members in one bounded lookup without probing the CLI for each phase.
    rows = runtime.db.execute(
        "SELECT p.conversation,m.model FROM review_phases p "
        "JOIN admin_model_observations m ON m.project=p.project AND m.host_scope=p.host_scope "
        "AND m.session_epoch=p.session_epoch AND m.conversation=p.conversation AND m.active=1 "
        "WHERE p.project=? AND p.host_scope=? AND p.session_epoch=? AND p.governance_epoch=? "
        "AND p.id IN (" + ",".join("?" for _ in ids) + ")",
        (project, runtime._session_scope(), runtime.session_epoch(), runtime.host_epoch(), *ids)).fetchall()
    return (len(rows) == len(ids) and len({row["model"] for row in rows}) == 1
            and any(row["conversation"] == frozen["executor_conversation"] for row in rows))


def prepare(runtime, project, *, force=False, _page_budget=3):
    """Called only in a writer transaction; viewing status never creates jobs."""
    from .review_evidence import prefer_short_refs, raw_packet
    from .admin import _fingerprint, _review_configuration, _executor_semantics
    from .admin_decisions import find_receipt, review_signature, dependency_signature
    from .admin_review_flow import evidence_readiness
    from .runtime import digest, encode
    from .phase_local_triage import is_routine
    cfg = policy(runtime, project)
    if cfg["mode"] != "phase":
        return
    from .phase_seal_recovery import recover as recover_seals
    from .phase_source_changes import prepare as prepare_source_changes
    recover_seals(runtime, project, limit=8, force=force)
    prepare_source_changes(runtime, project)
    from .admin_providers import executor_availability
    from .admin_queue import executor_backoff, shared_model_wait
    def executor_ready(conversation):
        plan = runtime.resolve_admin_executor(project, conversation)
        return executor_availability(plan)["cli_available"] and not executor_backoff(runtime, project, plan)
    for old in runtime.db.execute("SELECT b.* FROM phase_review_batches b WHERE b.project=? AND b.host_scope=? "
        "AND b.state IN ('pending','executor_waiting') AND b.session_epoch=? AND b.governance_epoch=?",
        (project, runtime._session_scope(), runtime.session_epoch(), runtime.host_epoch())).fetchall():
        bad = runtime.db.execute("SELECT 1 FROM admin_calls WHERE problem=? AND state IN "
            "('failed','timeout_unknown','account_changed_unknown','orphaned_unknown') AND retry_allowed=0", (old["problem_id"],)).fetchone()
        if bad:
            runtime.db.execute("UPDATE phase_review_batches SET state='blocked' WHERE problem_id=?", (old["problem_id"],))
            continue
        active = runtime.db.execute("SELECT 1 FROM admin_calls WHERE problem=? AND state IN ('reserved','launch_intent','started')",
                                    (old["problem_id"],)).fetchone()
        changed = runtime.db.execute("SELECT 1 FROM phase_review_members m JOIN problems p ON p.id=m.problem_id "
            "WHERE m.batch_id=? AND m.revision!=p.revision", (old["problem_id"],)).fetchone()
        if not changed and not active:
            frozen = json.loads(old["packet"])
            changed = _batch_sources_invalidated(runtime, project, old, frozen)
            if not changed and not _source_models_compatible(runtime, project, frozen):
                # An explicitly reopened paid attempt must not fan out into
                # multiple new calls. Keep its original evidence and identity.
                if runtime.db.execute("SELECT 1 FROM admin_calls WHERE project=? AND problem=? "
                                      "AND state NOT IN ('not_started','deduplicated') LIMIT 1",
                                      (project, old["problem_id"])).fetchone():
                    runtime.db.execute("UPDATE phase_review_batches SET state='executor_waiting' WHERE problem_id=?",
                                       (old["problem_id"],))
                    continue
                changed = True
        if not changed and not active:
            try:
                live_cfg = _review_configuration(runtime.admin_effective_config(project),
                    runtime.resolve_admin_executor(project, frozen["executor_conversation"]))
                for item in frozen["items"]:
                    fresh_packet = runtime.review_packet(project, item["problem"]["id"], max_chars=frozen["item_max_chars"])
                    if (review_signature(fresh_packet, live_cfg, _fingerprint(fresh_packet))
                            != review_signature(item, live_cfg, _fingerprint(item))):
                        changed = True
                        break
                if not changed:
                    for duplicate in runtime.db.execute("SELECT * FROM phase_review_members WHERE batch_id=? "
                                                        "AND state='duplicate_pending'", (old["problem_id"],)).fetchall():
                        fresh = runtime.review_packet(project, duplicate["problem_id"], max_chars=frozen["item_max_chars"])
                        if dependency_signature(fresh, _fingerprint(fresh)) != duplicate["context_signature"]:
                            changed = True
                            break
            except ValueError:
                # A missing current executor is not permission to select another model.
                runtime.db.execute("UPDATE phase_review_batches SET state='executor_waiting' WHERE problem_id=?",
                                   (old["problem_id"],))
                continue
        if changed and not active:
            runtime.db.execute("UPDATE phase_review_batches SET state='stale' WHERE problem_id=?", (old["problem_id"],))
            runtime.db.execute("UPDATE problems SET status='superseded' WHERE id=?", (old["problem_id"],))
            for identity in json.loads(old["phase_ids"]):
                runtime.db.execute("UPDATE review_phases SET state='sealed' WHERE id=? AND state='queued'", (identity,))
                runtime.db.execute("DELETE FROM phase_scan_progress WHERE phase_id=?", (identity,))
        elif not active:
            try:
                ready = executor_ready(json.loads(old["packet"])["executor_conversation"])
            except ValueError:
                ready = False
            runtime.db.execute("UPDATE phase_review_batches SET state=? WHERE problem_id=?",
                ("pending" if ready else "executor_waiting", old["problem_id"]))
    # Retained evidence-wait stages may remain partial indefinitely. Rotate the
    # bounded check window so their first page cannot hide later real updates.
    phases = runtime.db.execute("SELECT p.*,MAX(p.created,COALESCE(terminal.created,p.created)) ready_since,"
        + available_event_sql("terminal") + " terminal_available "
        "FROM review_phases p LEFT JOIN phase_scan_progress scan ON scan.phase_id=p.id "
        "LEFT JOIN events terminal ON terminal.project=p.project AND terminal.id=p.event_id "
        "WHERE p.project=? AND p.host_scope=? AND p.state IN ('sealed','partial','continuing','routine_deferred') "
        "AND p.session_epoch=? AND p.governance_epoch=? "
        "ORDER BY COALESCE(scan.last_checked,0),(p.state='sealed') DESC,p.created,p.id LIMIT 100",
        (project, runtime._session_scope(), runtime.session_epoch(), runtime.host_epoch())).fetchall()
    if not phases:
        return
    # The input budget and policy are shared within this preparation pass.
    # Keep validating source changes while the common model is unavailable.
    admin_config = runtime.admin_effective_config(project)
    settings = (admin_config["max_input_chars"], runtime.admin_policy(project)["policy_version"])
    model_wait = shared_model_wait(runtime, project, admin_config)
    groups, progress, routine_ids = {}, {}, set()
    for phase in phases:
        if not phase["terminal_available"]:
            runtime.db.execute("UPDATE review_phases SET state='invalidated' WHERE id=?", (phase["id"],))
            continue
        scan, dirty = _scan_progress(runtime, project, phase, cfg, settings=settings)
        progress[phase["id"]] = scan
        if not force and is_routine(runtime, project, phase):
            routine_ids.add(phase["id"])
            if phase["state"] != "routine_deferred":
                runtime.db.execute("UPDATE review_phases SET state='routine_deferred' WHERE id=?", (phase["id"],))
                phase = dict(phase, state="routine_deferred")
        elif phase["state"] == "routine_deferred":
            # A new case/changed public source must reopen local triage even if
            # it did not change the old case-scan signature. Never reuse a model
            # verdict here: this stage has only been held locally.
            runtime.db.execute("DELETE FROM phase_scan_progress WHERE phase_id=?", (phase["id"],))
            scan, _ = _scan_progress(runtime, project, phase, cfg, settings=settings)
            progress[phase["id"]] = scan
            runtime.db.execute("UPDATE review_phases SET state='sealed' WHERE id=?", (phase["id"],))
            phase = dict(phase, state="sealed")
        if phase["state"] in {"partial", "continuing"}:
            if scan["exhausted"] and not dirty:
                state = "partial" if scan["deferred"] or phase["omitted_sources"] else "completed"
                runtime.db.execute("UPDATE review_phases SET state=? WHERE id=?", (state, phase["id"]))
                continue
            if dirty and phase["state"] == "partial":
                runtime.db.execute("UPDATE review_phases SET state='continuing' WHERE id=?", (phase["id"],))
                phase = dict(phase, state="continuing")
        if model_wait:
            continue
        try:
            plan = runtime.resolve_admin_executor(project, phase["conversation"])
            if not executor_availability(plan)["cli_available"] or executor_backoff(runtime, project, plan):
                continue
        except ValueError:
            continue
        key = digest(_executor_semantics(plan))
        groups.setdefault(key, []).append(phase)
    now = time.time()
    phases = next((group for group in groups.values() if force or
                   _batch_trigger(group, cfg, routine_ids, now)), [])
    trigger_reason = "explicit_request" if force else _batch_trigger(phases, cfg, routine_ids, now)
    fresh = [row for row in phases if row["state"] in {"sealed", "routine_deferred"}]
    tail_due = trigger_reason == "max_wait"
    fresh_requires_continuation = not force and not tail_due and len(fresh) < cfg["every_phases"]
    fresh_ids = {row["id"] for row in fresh}
    if not phases or (len(fresh) < cfg["every_phases"] and not force and not tail_due
                      and not any(r["state"] == "continuing" for r in phases)):
        return
    if runtime.db.execute("SELECT 1 FROM phase_review_batches WHERE project=? AND host_scope=? AND state='pending' "
                          "AND session_epoch=? AND governance_epoch=?",
                          (project, runtime._session_scope(), runtime.session_epoch(), runtime.host_epoch())).fetchone():
        return
    # Real work always owns the first slots. Routine material can only fill
    # remaining capacity in an otherwise useful batch, never launch by itself.
    phases = ([row for row in phases if row["state"] == "continuing"][:5]
              + [row for row in fresh if row["id"] not in routine_ids][:cfg["every_phases"]]
              + [row for row in phases if row["state"] == "partial"][:5]
              + [row for row in fresh if row["id"] in routine_ids][:2]) if not force else phases
    phases = phases[:20]
    ids = [r["id"] for r in phases]
    ordinal = runtime.db.execute("SELECT COUNT(*) FROM phase_review_batches WHERE project=?", (project,)).fetchone()[0]
    batch_key = digest([project, runtime._session_scope(), ids, cfg["version"], ordinal])[:32]
    conversation = "phase-review:" + batch_key
    # Assemble under this writer transaction before recording the final scope.
    # The parent gains its source/revision once unused local stages are removed.
    parent = runtime._problem(project, conversation, "阶段集中审核 [" + batch_key + "]", "mixed", [])
    executor_conversation = next((phase["conversation"] for phase in reversed(phases)
                                  if phase["id"] not in routine_ids), phases[-1]["conversation"])
    items, seen, omitted, reused = [], set(), [], []
    duplicates, reused_ready, scanned_remainder, prior_deferred = [], set(), 0, 0
    scan_updates = {}
    try:
        review_cfg = _review_configuration(admin_config, runtime.resolve_admin_executor(project, executor_conversation))
    except ValueError:
        review_cfg = None
    maximum = admin_config["max_input_chars"]
    empty_batch = batch_packet(parent, ids, [], executor_conversation, maximum)
    char_limit = item_char_budget(maximum, empty_batch)
    for phase in phases:
        if fresh_requires_continuation and phase["id"] in fresh_ids and not items:
            # Local reuse of an old evidence-wait receipt is not a model batch
            # that can carry new stages before their configured frequency.
            continue
        if phase["id"] in routine_ids and (not items or len(items) >= 8):
            continue
        before_phase = (len(items), len(duplicates), len(omitted), len(reused))
        source_sql, source_args = _case_source(runtime, project, phase)
        source_sql += (
            "AND NOT EXISTS(SELECT 1 FROM phase_review_members m WHERE m.project=p.project AND m.problem_id=p.id "
            "AND m.revision=p.revision AND m.state IN ('candidate','skip','governance')) ")
        scan = progress[phase["id"]]
        previous_key = json.loads(scan["cursor"]) if scan["cursor"] else [-1, 0, ""]
        rows = runtime.db.execute("WITH eligible AS (SELECT p.id,p.knowledge_id,p.created,CASE "
            "WHEN p.knowledge_id IS NOT NULL THEN 0 WHEN p.summary LIKE '阶段公开记录：%' THEN 1 ELSE 2 END priority" +
            source_sql + ") SELECT * FROM eligible WHERE (priority,created,id)>(?,?,?) "
            "ORDER BY priority,created,id LIMIT 101", (*source_args, *previous_key)).fetchall()
        more = len(rows) > 100
        rows = rows[:100]
        deferred = 0
        last_key = previous_key
        for source_index, source in enumerate(rows):
            if len(items) >= 8:
                omitted.extend(r["id"] for r in rows[source_index:] if r["id"] not in seen)
                more = True
                break
            current_key = [source["priority"], source["created"], source["id"]]
            before_current = last_key
            last_key = current_key
            if source["id"] in seen:
                continue
            seen.add(source["id"])
            blocked = runtime.db.execute("SELECT 1 FROM admin_calls a WHERE a.project=? AND a.problem=? AND retry_allowed=0 "
                "AND state NOT IN ('not_started','deduplicated') AND NOT EXISTS(SELECT 1 FROM review_receipts r "
                "WHERE r.project=a.project AND r.call_id=a.id)", (project, source["id"])).fetchone()
            if blocked:
                omitted.append(source["id"])
                deferred += 1
                continue
            packet = runtime.review_packet(project, source["id"], max_chars=max(1000, char_limit))
            if packet.get("incomplete") or evidence_readiness(packet):
                omitted.append(source["id"])
                deferred += 1
                continue
            signature = _fingerprint(packet)
            if review_cfg:
                from .admin_workload import hold_unchanged_review
                if hold_unchanged_review(runtime, project, packet, signature, review_cfg):
                    reused.append(source["id"])
                    omitted.append(source["id"])
                    deferred += 1
                    continue
            blocked = runtime.db.execute("SELECT 1 FROM phase_review_members m JOIN admin_calls a "
                "ON a.project=m.project AND a.problem=m.batch_id WHERE m.project=? AND m.evidence_signature=? "
                "AND a.retry_allowed=0 AND a.state NOT IN ('not_started','deduplicated') "
                "AND NOT EXISTS(SELECT 1 FROM review_receipts r WHERE r.project=a.project AND r.call_id=a.id)",
                (project, signature)).fetchone()
            if blocked:
                omitted.append(source["id"])
                deferred += 1
                continue
            previous = find_receipt(runtime, project, review_signature(packet, review_cfg, signature)) if review_cfg else None
            if previous:
                from .admin_decisions import persist_receipt, receipt_for_problem
                waiting = previous["decision"] == "needs_evidence"
                existing = receipt_for_problem(runtime, project, source["id"], packet["problem"]["revision"],
                                               review_signature(packet, review_cfg, signature))
                if previous["problem"] != source["id"] and not existing:
                    persist_receipt(runtime, project, packet, signature, review_signature(packet, review_cfg, signature), None,
                        {"decision": "needs_evidence" if waiting else "skip",
                         "reason": "Equivalent reviewed material; not independent verification",
                         "previous_decision": previous["decision"], "duplicate_of": previous["call_id"]},
                        duplicate_of=previous["call_id"])
                if waiting:
                    omitted.append(source["id"])
                    deferred += 1
                    reused.append(source["id"])
                    continue
                duplicates.append(packet)
                reused_ready.add(source["id"])
                reused.append(source["id"])
                continue
            if any(_fingerprint(item) == signature and dependency_signature(item, signature) == dependency_signature(packet, signature)
                   for item in items):
                reused.append(source["id"])
                duplicates.append(packet)
                continue  # Comparison reuse only, never independent verification.
            # Test the actual wrapper, not just the sum of member characters.
            # An oversized member remains uncovered; it cannot pin a ready sibling.
            candidate_body = batch_packet(parent, ids, items + [packet], executor_conversation, char_limit,
                omitted=omitted, reused=reused, prior_deferred=prior_deferred,
                continuation=bool(scanned_remainder), omitted_sources=sum(p["omitted_sources"] for p in phases))
            candidate_body = raw_packet(candidate_body)
            from .admin_usage import estimate_reservation
            visible_instruction = instruction(candidate_body)
            estimate = estimate_reservation(runtime, project, visible_instruction, phase=True)
            if len(visible_instruction) > maximum or not estimate["admitted"]:
                if items:
                    last_key = before_current
                    more = True
                    break
                omitted.append(source["id"])
                deferred += 1
                continue
            items.append(packet)
        if (phase["id"] in routine_ids or (fresh_requires_continuation and phase["id"] in fresh_ids)) and (
                len(items), len(duplicates)) == before_phase[:2]:
            # Merely probing a locally held stage is not evidence of inclusion.
            # Preserve its cursor and local state when the remaining character
            # or token budget cannot carry a single item or supported reuse.
            del omitted[before_phase[2]:]
            del reused[before_phase[3]:]
            continue
        prior_deferred += scan["deferred"]
        scan_updates[phase["id"]] = {"cursor": last_key, "more": more,
            "deferred": scan["deferred"] + deferred,
            "included": {item["problem"]["id"] for item in items[before_phase[0]:] + duplicates[before_phase[1]:]}}
        scanned_remainder += int(more)
    # Unused locally held stages do not become queued or count as reviewed.
    phases = [phase for phase in phases if phase["id"] in scan_updates]
    ids = [phase["id"] for phase in phases]
    request, _ = runtime._event(project, conversation, "PhaseReviewRequested", {"phase_ids": ids},
                                event_id="phase-review:" + batch_key, outcome="reported")
    parent = runtime._problem(project, conversation, "阶段集中审核 [" + batch_key + "]", "mixed", [request["id"]])
    body = batch_packet(parent, ids, items, executor_conversation, char_limit, omitted=omitted, reused=reused,
        prior_deferred=prior_deferred, continuation=bool(scanned_remainder),
        omitted_sources=sum(p["omitted_sources"] for p in phases),
        complete=not omitted and not prior_deferred and not scanned_remainder and not any(p["omitted_sources"] for p in phases))
    body = raw_packet(body)
    for identity, scan in scan_updates.items():
        runtime.db.execute("UPDATE phase_scan_progress SET cursor=?,deferred=?,exhausted=? WHERE phase_id=?",
            (encode(scan["cursor"]), scan["deferred"], int(not scan["more"]), identity))
    # The final diagnostics are bounded as well. No queued batch may be too big
    # for the very same admission function that will launch it.
    from .admin_usage import estimate_reservation
    base_omitted_ids = body["omitted_problem_ids"]
    base_omitted_count = body["omitted_problem_count"]
    removed_ids = []
    held_fresh = set()
    while True:
        included_signatures = {(_fingerprint(item), dependency_signature(item, _fingerprint(item)))
                               for item in body["items"]}
        supported_duplicates, unsupported_ids = [], []
        for item in duplicates:
            identity = item["problem"]["id"]
            signature = _fingerprint(item)
            if identity in reused_ready or (signature, dependency_signature(item, signature)) in included_signatures:
                supported_duplicates.append(item)
            else:
                unsupported_ids.append(identity)
        retained = {item["problem"]["id"] for item in body["items"] + supported_duplicates}
        held_fresh = {identity for identity in ids if fresh_requires_continuation and identity in fresh_ids
                      and not scan_updates[identity]["included"].intersection(retained)}
        body["phase_ids"] = [identity for identity in ids if identity not in held_fresh]
        if held_fresh and body["phase_ids"]:
            remaining = [row for row in phases if row["id"] not in held_fresh]
            body["executor_conversation"] = next((row["conversation"] for row in reversed(remaining)
                if row["id"] not in routine_ids), remaining[-1]["conversation"])
        # Removing a representative can also remove its duplicate-reuse proof.
        # Account for those diagnostics before the final size check, not after.
        body["omitted_problem_ids"] = (base_omitted_ids + removed_ids + unsupported_ids)[:32]
        body["omitted_problem_count"] = base_omitted_count + len(removed_ids) + len(unsupported_ids)
        if removed_ids or unsupported_ids:
            body["coverage_complete"] = False
        visible_instruction = instruction(body)
        if (not body["items"] or (len(visible_instruction) <= maximum
                and estimate_reservation(runtime, project, visible_instruction, phase=True)["admitted"])):
            break
        removed = body["items"].pop()
        removed_ids.append(removed["problem"]["id"])
        for identity in ids:
            runtime.db.execute("DELETE FROM phase_scan_progress WHERE phase_id=?", (identity,))
    # batch_packet owns its list. Only the final admitted members may receive
    # pending rows; a removed case must remain available to a later scan.
    body = prefer_short_refs(body, lambda value: len(instruction(value)) <= maximum
        and estimate_reservation(runtime, project, instruction(value), phase=True)["admitted"])
    # Freeze the actual selector cause without sending it to the model. It
    # shares the authoritative batch write, needs no extra event/query, and
    # must never be reconstructed from a later policy or a model's verdict.
    body["_local_admission"] = {"version": 1,
        "trigger_reason": trigger_reason,
        "every_phases": cfg["every_phases"], "max_wait_seconds": cfg["max_wait_seconds"]}
    items = body["items"]
    duplicates = supported_duplicates
    for identity in held_fresh:
        # Final wrapper admission can remove a fresh stage's last contribution.
        # Restore its pre-selection cursor and keep it outside this paid batch.
        before = progress[identity]
        runtime.db.execute("INSERT INTO phase_scan_progress(phase_id,signature,cursor,deferred,exhausted,last_checked) "
            "VALUES(?,?,?,?,?,?) ON CONFLICT(phase_id) DO UPDATE SET signature=excluded.signature,cursor=excluded.cursor,"
            "deferred=excluded.deferred,exhausted=excluded.exhausted,last_checked=excluded.last_checked",
            (identity, before["signature"], before["cursor"], before["deferred"], before["exhausted"], before["last_checked"]))
        del scan_updates[identity]
    phases = [phase for phase in phases if phase["id"] not in held_fresh]
    ids = body["phase_ids"]
    from .review_input_cost import input_cost_snapshot
    body["_local_admission"]["input_cost"] = input_cost_snapshot(
        body, outer_prefix=PHASE_PREFIX, schema=response_schema())
    runtime.db.execute("INSERT INTO phase_review_batches VALUES(?,?,?,?,?,?,?,?,'pending',?,NULL)",
        (project, parent["id"], runtime._session_scope(), runtime.session_epoch(), runtime.host_epoch(), cfg["version"],
         encode(ids), encode(body), time.time()))
    for item in items:
        p = item["problem"]
        signature = _fingerprint(item)
        runtime.db.execute("INSERT INTO phase_review_members VALUES(?,?,?,?,?,'pending',?)",
            (project, parent["id"], p["id"], p["revision"], signature, dependency_signature(item, signature)))
    for item in duplicates:
        p = item["problem"]
        signature = _fingerprint(item)
        runtime.db.execute("INSERT OR IGNORE INTO phase_review_members VALUES(?,?,?,?,?,?,?)",
            (project, parent["id"], p["id"], p["revision"], signature,
             'skip' if p["id"] in reused_ready else 'duplicate_pending', dependency_signature(item, signature)))
    for identity in ids:
        runtime.db.execute("UPDATE review_phases SET state='queued' WHERE id=?", (identity,))
    if not items:
        runtime.db.execute("UPDATE phase_review_members SET state='skip' WHERE batch_id=? AND state='duplicate_pending'",
                           (parent["id"],))
        runtime.db.execute("UPDATE problems SET status='deferred' WHERE id=?", (parent["id"],))
        runtime.db.execute("UPDATE phase_review_batches SET state='no_ready_material' WHERE problem_id=?", (parent["id"],))
        for identity in ids:
            state = ("continuing" if scan_updates[identity]["more"] else
                     "partial" if not body["coverage_complete"] else "completed")
            runtime.db.execute("UPDATE review_phases SET state=? WHERE id=?", (state, identity))
        if scanned_remainder and _page_budget > 1:
            prepare(runtime, project, _page_budget=_page_budget-1)


def packet(runtime, project, problem_id, *, _local_recheck=False):
    from .runtime import ContractError
    row = runtime.db.execute("SELECT * FROM phase_review_batches WHERE project=? AND problem_id=?",
                             (project, problem_id)).fetchone()
    if not row:
        return None
    cfg = policy(runtime, project)
    states = {"pending", "blocked"} if _local_recheck else {"pending"}
    if (row["state"] not in states or row["host_scope"] != runtime._session_scope()
            or row["session_epoch"] != runtime.session_epoch() or row["governance_epoch"] != runtime.host_epoch()
            or row["policy_version"] != cfg["version"] or cfg["mode"] != "phase"):
        raise ContractError("phase review context changed")
    frozen = json.loads(row["packet"])
    if _batch_sources_invalidated(runtime, project, row, frozen):
        raise ContractError("phase review source invalidated")
    if not _source_models_compatible(runtime, project, frozen):
        raise ContractError("phase review source model changed")
    return frozen


def accept(runtime, project, reserved, response):
    from .admin import _accept_response, _fingerprint, _review_configuration, validate_review_call, ResponseRejected
    from .mcp import validate
    from .admin_decisions import persist_receipt, review_signature, dependency_signature
    from .admin_lifecycle import validate_call
    from .runtime import ContractError, encode
    parent = reserved["packet"]
    try:
        validate(response, response_schema())
    except ContractError as exc:
        raise ResponseRejected("response_schema_invalid", "response") from exc
    if response["candidate"] is not None or response.get("proposal") is not None:
        raise ResponseRejected("phase_aggregate_ambiguous", "response.candidate")
    validate_review_call(runtime, reserved)
    live = packet(runtime, project, parent["problem"]["id"], _local_recheck=bool(reserved.get("_local_recheck")))
    runtime.assert_admin_executor_snapshot(project, reserved["provider_plan"], reserved["provider_plan"].get("conversation"))
    current = runtime.db.execute("SELECT revision FROM problems WHERE project=? AND id=?", (project, parent["problem"]["id"])).fetchone()
    if live != parent or not current or current[0] != parent["problem"]["revision"] or len(encode(response).encode("utf-8")) > 60000:
        raise ContractError("phase review snapshot or output changed")
    expected = {item["problem"]["id"]: item for item in parent["items"]}
    values = response.get("items")
    if not isinstance(values, list) or len(values) != len(expected) or {v.get("problem_id") for v in values} != set(expected):
        raise ContractError("phase review must return exactly one result per visible case")
    results = []
    cfg = _review_configuration(runtime.admin_effective_config(project), reserved["provider_plan"])
    cfg["auto_publish"] = reserved["publication_enabled_at_reservation"]
    cfg["publication_mode"] = reserved["publication_mode_at_reservation"]
    # Compare every frozen case before publishing any sibling result. Internal writes
    # must not appear to be concurrent external evidence changes in later items.
    for item in expected.values():
        fresh = runtime.review_packet(project, item["problem"]["id"], max_chars=parent["item_max_chars"])
        if (fresh["problem"]["revision"] != item["problem"]["revision"]
                or review_signature(fresh, cfg, _fingerprint(fresh)) != review_signature(item, cfg, _fingerprint(item))):
            raise ContractError("phase case evidence or comparison changed")
    duplicates = []
    for duplicate in runtime.db.execute("SELECT * FROM phase_review_members WHERE batch_id=? AND state='duplicate_pending'",
                                        (parent["problem"]["id"],)).fetchall():
        fresh = runtime.review_packet(project, duplicate["problem_id"], max_chars=parent["item_max_chars"])
        if (fresh["problem"]["revision"] != duplicate["revision"] or _fingerprint(fresh) != duplicate["evidence_signature"]
                or dependency_signature(fresh, duplicate["evidence_signature"]) != duplicate["context_signature"]):
            raise ContractError("duplicate phase evidence or comparison changed")
        duplicates.append((duplicate, fresh))
    source_results = {}
    for index, value in enumerate(values):
        item = expected[value["problem_id"]]
        child = dict(reserved, packet=item, phase_context=None, multi_candidate_allowed=True, frozen_batch_verified=True,
                     evidence_signature=_fingerprint(item), review_signature=review_signature(item, cfg, _fingerprint(item)),
                     selected={"id": item["problem"]["id"], "revision": item["problem"]["revision"],
                               "source_task_updated": None})
        from .admin_workload import evidence_wait_signature
        child["evidence_wait_signature"] = evidence_wait_signature(item, cfg, child["evidence_signature"])
        try:
            result = _accept_response(runtime, project, child, {k: v for k, v in value.items() if k != "problem_id"})
        except ResponseRejected as exc:
            raise ResponseRejected(exc.code, "response.items[" + str(index) + "]." + exc.path.removeprefix("response.")) from exc
        source_results[(child["evidence_signature"], dependency_signature(item, child["evidence_signature"]))] = result
        results.append(result)
        runtime.db.execute("UPDATE phase_review_members SET state=? WHERE batch_id=? AND problem_id=?",
                           (result["status"], parent["problem"]["id"], item["problem"]["id"]))
    for duplicate, fresh in duplicates:
        source_result = source_results[(duplicate["evidence_signature"], duplicate["context_signature"])]
        decision = "needs_evidence" if source_result["status"] == "needs_evidence" else "skip"
        persist_receipt(runtime, project, fresh, duplicate["evidence_signature"],
            review_signature(fresh, cfg, duplicate["evidence_signature"]), reserved["call_id"],
            {"decision": decision, "reason": "Equivalent reviewed material; not independent verification",
             "duplicate_of": reserved["call_id"]}, duplicate_of=reserved["call_id"])
        runtime.db.execute("UPDATE phase_review_members SET state=? WHERE batch_id=? AND problem_id=?",
                           (decision, parent["problem"]["id"], duplicate["problem_id"]))
    aggregate = ("candidate" if any(r["status"] == "candidate" for r in results) else
                 "needs_evidence" if any(r["status"] == "needs_evidence" for r in results) else
                 "governance" if any(r["status"] == "governance" for r in results) else "skip")
    response["decision"] = aggregate
    result = {"status": aggregate, "decision": aggregate,
              "reason": "phase batch completed; independent per-case receipts retained", "call_id": reserved["call_id"],
              "purpose": "phase_review", "items": results, "coverage_complete": parent["coverage_complete"],
              "omitted_problem_ids": parent["omitted_problem_ids"]}
    # Keep the single actual call authoritative; child results do not create paid calls.
    persist_receipt(runtime, project, parent, reserved["evidence_signature"], reserved["review_signature"],
                    reserved["call_id"], result)
    runtime.db.execute("UPDATE phase_review_batches SET state='completed',result=? WHERE problem_id=?",
                       (encode(result), parent["problem"]["id"]))
    for identity in parent["phase_ids"]:
        phase = runtime.db.execute("SELECT * FROM review_phases WHERE id=?", (identity,)).fetchone()
        source_sql, source_args = _case_source(runtime, project, phase)
        waiting = runtime.db.execute("SELECT 1" + source_sql +
            "AND EXISTS(SELECT 1 FROM phase_review_members m WHERE m.batch_id=? AND m.problem_id=p.id "
            "AND m.revision=p.revision AND m.state='needs_evidence') LIMIT 1",
            (*source_args, parent["problem"]["id"])).fetchone()
        if waiting:
            # A completed main review may still await proof. Keep that phase
            # dormant but wakeable when its real source revision changes.
            runtime.db.execute("UPDATE phase_scan_progress SET deferred=deferred+1 WHERE phase_id=?", (identity,))
        runtime.db.execute("UPDATE review_phases SET state=? WHERE id=?",
                           ("completed" if parent["coverage_complete"] and not waiting else "continuing", identity))
    prepare(runtime, project)
    return result
