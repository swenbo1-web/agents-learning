"""任务合同、写入版本与执行轮次分别保存，避免旧会话结果覆盖新任务。"""
from __future__ import annotations

import json
import time
import uuid


def ensure_task_results(db):
    db.execute("CREATE TABLE IF NOT EXISTS task_result_states("
               "project TEXT NOT NULL,id TEXT NOT NULL,revision INTEGER NOT NULL,"
               "write_version INTEGER NOT NULL,body TEXT NOT NULL,"
               "PRIMARY KEY(project,id,revision,write_version))")


def _contract_scope(scope):
    # The top-level result reports delivery; it cannot grant execution rights.
    # Keep every other field (including nested result keys) in the contract.
    return {key: value for key, value in scope.items() if key != "result"}


class TaskControlMixin:
    def _empty_delivery_resume(self, previous):
        """The last root boundary must resume this exact delivered task version."""
        if self.host != "codex" or not previous or previous["status"] != "delivered":
            return False
        # Look only in the delivered suffix. Intervening tools (including the
        # task_update call itself) are not new prompts or session boundaries.
        event = self.db.execute(
            "WITH recent AS (SELECT rowid AS n FROM events "
            "WHERE project=? AND conversation=? AND created>=? ORDER BY created DESC,rowid DESC LIMIT 64) "
            "SELECT type,task_id,task_revision,task_write_version,task_status,outcome,payload "
            "FROM recent CROSS JOIN events ON events.rowid=recent.n WHERE agent IS NULL "
            "AND type IN ('SessionStart','UserPromptSubmit','Interrupt','Stop') "
            "ORDER BY created DESC,events.rowid DESC LIMIT 1",
            (previous["project"], previous["conversation"], previous["updated"])).fetchone()
        if (not event or event["type"] != "SessionStart" or event["outcome"] == "invalidated"
                or event["task_status"] != "delivered" or event["task_id"] != previous["id"]
                or event["task_revision"] != previous["revision"]
                or event["task_write_version"] != previous["write_version"]):
            return False
        try:
            payload = json.loads(event["payload"])
        except (ValueError, RecursionError):
            return False
        return (isinstance(payload, dict) and payload.get("source") == "resume"
                and type(payload.get("host_epoch")) is int and payload["host_epoch"] == self.session_epoch()
                and payload.get("agent_identity_known") is False and not payload.get("agent_type")
                and not any(payload.get(k) for k in ("prompt", "prompt_chars", "prompt_truncated", "truncated")))

    def task_update(self, project, conversation_id, goal, scope=None, expected_revision=None, status=None,
                    new_task=False, context_handle=None, expected_epoch=None, *, expected_task_id=None,
                    expected_write_version=None, resume=False, _switch_input_digest=None):
        # 延迟导入避免 Runtime 组合本 mixin 时形成循环依赖。
        from .execution import validate_scope
        from .runtime import ContractError, TASK_STATUSES, clean, encode

        if not isinstance(conversation_id, str) or not conversation_id.strip() or not isinstance(goal, str) or not goal.strip():
            raise ContractError("conversation_id and goal are required")
        if status is not None and (not isinstance(status, str) or status not in TASK_STATUSES):
            raise ContractError("invalid task status")
        if not isinstance(new_task, bool) or not isinstance(resume, bool):
            raise ContractError("new_task and resume must be booleans")
        if scope is not None and not isinstance(scope, dict):
            raise ContractError("scope must be an object")
        for name, value in (("expected_revision", expected_revision), ("expected_write_version", expected_write_version)):
            if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value < 0):
                raise ContractError(f"{name} must be a nonnegative integer")
        if expected_task_id is not None and (not isinstance(expected_task_id, str) or not expected_task_id):
            raise ContractError("expected_task_id must be a nonempty string")
        if resume and (new_task or status not in {None, "active"}):
            raise ContractError("resume requires an existing task and active status")

        with self.transaction():
            self.assert_session_epoch(expected_epoch)
            if context_handle is not None:
                access = self.access_context(project, context_handle, conversation_id, expected_epoch)
                if access["agent_id"]:
                    raise ContractError("parent_task_read_only: subagents cannot overwrite the parent task")
            self.bind_session(project, conversation_id)
            previous = self.task(project, conversation_id)
            revision = previous["revision"] if previous else 0
            write_version = previous["write_version"] if previous else 0

            if previous:
                # 合同 revision 允许状态变化且会在新任务重置，不能作为并发写入凭据。
                has_expectation = any(value is not None for value in
                                      (expected_task_id, expected_write_version, expected_revision))
                if (context_handle is not None or has_expectation) and (
                        expected_task_id is None or expected_write_version is None):
                    raise ContractError("task_expectation_required: supply expected_task_id and expected_write_version")
                if expected_task_id is not None and expected_task_id != previous["id"]:
                    raise ContractError("stale task identity")
            elif expected_task_id is not None:
                raise ContractError("stale task identity")
            if expected_write_version is not None and write_version != expected_write_version:
                raise ContractError("stale task write version")
            if expected_revision is not None and revision != expected_revision:
                raise ContractError("stale task revision")
            if resume and not previous:
                raise ContractError("resume requires an existing task")

            effective_scope = scope if scope is not None else previous["scope"] if previous and not new_task else {}
            goal, effective_scope = clean(goal), validate_scope(clean(effective_scope))
            # 更新目标时未传状态不能默默重新开启已取消或已交付任务。
            effective_status = "active" if resume else status if status is not None else (
                previous["status"] if previous and not new_task else "active")
            if previous and not new_task and previous["status"] != "active" and effective_status == "active" and not resume:
                raise ContractError("resume_required: explicitly resume the inactive task")
            if previous and not new_task and (previous["goal"], previous["scope"], previous["status"]) == (
                    goal, effective_scope, effective_status):
                return previous

            changed_contract = (not previous or new_task or previous["goal"] != goal
                                or _contract_scope(previous["scope"]) != _contract_scope(effective_scope))
            next_revision = 1 if new_task or not previous else revision + int(changed_contract)
            task_id = previous["id"] if previous and not new_task else str(uuid.uuid4())
            next_write_version = write_version + 1
            fence = changed_contract or resume or (previous and previous["status"] != effective_status and effective_status != "active")
            execution_epoch = previous["execution_epoch"] + int(bool(fence)) if previous else 1
            now = time.time()
            self.db.execute(
                "INSERT INTO tasks(id,project,conversation,revision,goal,scope,status,updated,write_version,execution_epoch) "
                "VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(project,conversation) DO UPDATE SET "
                "id=excluded.id,revision=excluded.revision,goal=excluded.goal,scope=excluded.scope,status=excluded.status,"
                "updated=excluded.updated,write_version=excluded.write_version,execution_epoch=excluded.execution_epoch",
                (task_id, project, conversation_id, next_revision, goal, encode(effective_scope), effective_status,
                 now, next_write_version, execution_epoch))
            # 合同快照只在首次形成时写入；状态变化另留精确历史。
            self.db.execute("INSERT OR IGNORE INTO task_snapshots VALUES(?,?,?,?,?,?,?,?)",
                            (project, task_id, next_revision, conversation_id, goal, encode(effective_scope), effective_status, now))
            self.db.execute("INSERT INTO task_states(project,id,revision,write_version,conversation,status,execution_epoch,updated) "
                            "VALUES(?,?,?,?,?,?,?,?)",
                            (project, task_id, next_revision, next_write_version, conversation_id, effective_status,
                             execution_epoch, now))
            # Keep result metadata by write version, without rewriting the
            # immutable revision snapshot. Events may be truncated, so their
            # preview cannot restore the authoritative result later.
            # Keep the legacy fallback for a live connection missing the extension.
            ensure_task_results(self.db)
            self.db.execute("INSERT INTO task_result_states VALUES(?,?,?,?,?)",
                            (project, task_id, next_revision, next_write_version,
                             encode({"result": effective_scope["result"]} if "result" in effective_scope else {})))
            update = {"goal": goal, "scope": effective_scope, "status": effective_status,
                      "write_version": next_write_version, "execution_epoch": execution_epoch}
            if (self.host == "codex" and new_task and previous and context_handle
                    and _switch_input_digest and effective_status == "active"):
                from .codex_receipts import switch_pre_event
                pre = switch_pre_event(self, previous, _switch_input_digest)
                if pre:
                    # An optional receipt link must never displace the contract
                    # or the write version needed by phase request capture.
                    linked = {**update, "switch_pre_event": pre}
                    if len(encode(linked)) <= self.config["event_max_chars"]:
                        update = linked
            self._event(project, conversation_id, "TaskUpdate", update,
                        task_id=task_id, task_revision=next_revision)
            if changed_contract:
                from .automatic_relevance import AWAITING_GOAL, GOAL_READY
                # An empty resume supplies no subject. Only an explicit new
                # active task can supply it, and a second replacement cannot
                # inherit an unconsumed refresh from the first.
                resumed = new_task and effective_status == "active" and self._empty_delivery_resume(previous)
                pending = None if self.host == "codex" and new_task else GOAL_READY
                self.db.execute("UPDATE contexts SET epoch=epoch+1,injected='[]',last_query='',"
                                "retrieval_signature=CASE WHEN ? AND (retrieval_signature IN (?,?) "
                                "OR retrieval_signature GLOB ?) THEN replace(retrieval_signature,?,?) ELSE ? END,"
                                "retrieval_refs='[]' WHERE project=? AND conversation=?",
                                (effective_status == "active", AWAITING_GOAL, pending,
                                 AWAITING_GOAL + ':*', AWAITING_GOAL, GOAL_READY,
                                 GOAL_READY if resumed else "", project, conversation_id))
                # A dispatched child retrieves its immutable assignment snapshot,
                # not this new parent contract. Keep its delivery coverage; real
                # compaction, assignment/host changes and risk notices retain
                # their independent boundaries. Unknown legacy children reset.
                self.db.execute("UPDATE subagent_contexts SET epoch=epoch+1,injected='[]',last_query='',"
                    "retrieval_signature='',retrieval_refs='[]' WHERE project=? AND conversation=? "
                    "AND NOT EXISTS(SELECT 1 FROM assignments a JOIN context_access c ON c.handle=a.context_handle "
                    "WHERE a.project=subagent_contexts.project AND a.conversation=subagent_contexts.conversation "
                    "AND a.agent=subagent_contexts.agent AND a.host_epoch=? AND a.task_id IS NOT NULL "
                    "AND c.project=a.project AND c.conversation=a.conversation AND c.agent=a.agent "
                    "AND c.host_epoch=a.host_epoch)", (project, conversation_id, self.session_epoch()))
            from .phase_review import arm
            from .phase_window import task_changed
            current = self.task(project, conversation_id)
            task_changed(self, project, conversation_id, previous, current, changed_contract=changed_contract, resume=resume)
            arm(self, project, conversation_id, previous, current,
                result_only=not changed_contract and previous["scope"] != current["scope"])
            # 在事务内取得回执，避免提交后被并发写入替换成另一项任务。
            return self.task(project, conversation_id)

    def task_snapshot(self, project, task_id, revision, write_version=None):
        from .runtime import clean

        row = self.db.execute("SELECT * FROM task_snapshots WHERE project=? AND id=? AND revision=?",
                              (project, task_id, revision)).fetchone()
        if not row:
            return None
        result = dict(row)
        result["scope"] = json.loads(result["scope"])
        if write_version is not None:
            state = self.db.execute("SELECT * FROM task_states WHERE project=? AND id=? AND revision=? AND write_version=?",
                                    (project, task_id, revision, write_version)).fetchone()
            if not state:
                return None
            for key in ("status", "write_version", "execution_epoch", "updated"):
                result[key] = state[key]
            if self.db.execute("SELECT 1 FROM sqlite_master WHERE name='task_result_states'").fetchone():
                metadata = self.db.execute("SELECT body FROM task_result_states WHERE project=? AND id=? "
                    "AND revision=? AND write_version<=? ORDER BY write_version DESC LIMIT 1",
                    (project, task_id, revision, write_version)).fetchone()
                if metadata:
                    body = json.loads(metadata[0])
                    result["scope"].pop("result", None)
                    if "result" in body:
                        result["scope"]["result"] = body["result"]
        return clean(result)
