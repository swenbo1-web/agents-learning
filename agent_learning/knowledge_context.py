"""有界检索、实际展示台账和完整通知；资料不签发执行权限。"""
from __future__ import annotations

from contextlib import contextmanager
import json
import re
import sqlite3
import time


from .continuation import is_continuation_query as _continuation_query


# A cleared topic differs from a fresh task with no prompt. This sentinel
# shares the lifetime and optimistic checks of the existing retrieval cache.
_DISMISSED = "dismissed"


def _parent_tool_receipt(raw, conversation):
    """Only a named parent tool without an explicit binding can relay one."""
    if (not isinstance(raw, dict) or raw.get("hook_event_name") != "PreToolUse"
            or raw.get("session_id") != conversation or raw.get("agent_id") or raw.get("agent_type")
            or not isinstance(raw.get("tool_input"), dict) or "context_handle" in raw["tool_input"]):
        return False
    return all(isinstance(raw.get(k), str) and raw[k].strip()
               for k in ("turn_id", "tool_use_id", "tool_name"))


class KnowledgeContextMixin:
    def _context_state(self, project, conversation, agent_id=None):
        if agent_id:
            return "subagent_contexts", "project=? AND conversation=? AND agent=?", (project, conversation, agent_id)
        return "contexts", "project=? AND conversation=?", (project, conversation)

    def _ensure_context(self, project, conversation, agent_id=None):
        table, where, key = self._context_state(project, conversation, agent_id)
        columns = "project,conversation,agent" if agent_id else "project,conversation"
        self.db.execute(f"INSERT OR IGNORE INTO {table}({columns}) VALUES({','.join('?' for _ in key)})", key)
        return table, where, key

    @contextmanager
    def _recall_snapshot(self, project, conversation, agent_id, *, reuse):
        """Read a warm tool context without competing for SQLite's writer."""
        if reuse:
            table, where, key = self._context_state(project, conversation, agent_id)
            self.db.execute("BEGIN")
            try:
                row = self.db.execute(f"SELECT * FROM {table} WHERE {where}", key).fetchone()
                if row is not None:
                    yield table, where, key, dict(row)
                    return
            finally:
                self.db.rollback()
        # Release a cold read snapshot before acquiring the writer. Never
        # attempt a read-to-write promotion against a newer WAL snapshot.
        with self.transaction():
            yield None

    @staticmethod
    def _source_state(item):
        from .source_caveats import context_caveat
        caveat = context_caveat(item)
        return {"health": item.get("source_health", "missing"),
                **({"source_caveat": caveat} if caveat else {}),
                "maturity": item.get("maturity", "candidate"),
                "current_tool_success": item.get("current_tool_success", False),
                "problem_changed": item.get("problem_changed", any(s.get("problem_changed", False) for s in item.get("sources", []))),
                "pending_counterexample_count": item.get("pending_counterexample_count", 0)}

    def _record_exposure(self, project, conversation, agent_id, items, injected=False, file_observations=None):
        from .runtime import encode
        from .context_files import delivered_state
        table, where, key = self._ensure_context(project, conversation, agent_id)
        row = self.db.execute(f"SELECT * FROM {table} WHERE {where}", key).fetchone()
        shown = list(dict.fromkeys(json.loads(row["shown"])))
        current = list(dict.fromkeys(json.loads(row["injected"])))
        states = dict(json.loads(row["source_states"]))
        for item in items:
            identity = f"{item['knowledge_id']}@{item['revision']}"
            state = self._source_state(item)
            previous = self.db.execute("SELECT state FROM context_exposures WHERE project=? AND conversation=? "
                "AND agent=? AND knowledge_id=? AND revision=?", (project, conversation, agent_id or "",
                item["knowledge_id"], item["revision"])).fetchone()
            previous_files = json.loads(previous["state"]).get("_files", {}) if previous else {}
            if previous_files:
                state["_files"] = previous_files
            if file_observations is not None:
                delivered_state(state, file_observations.get(identity))
            # 使用返回快照里的来源版本，不把读完后发生的变化误记为已经展示。
            self.db.execute("INSERT INTO context_exposures VALUES(?,?,?,?,?,?,?,?) "
                "ON CONFLICT(project,conversation,agent,knowledge_id,revision) DO UPDATE SET "
                "state=excluded.state,source_version=excluded.source_version,updated=excluded.updated",
                (project, conversation, agent_id or "", item["knowledge_id"], item["revision"],
                 encode(state), item.get("source_version", -1), time.time()))
            if identity not in shown:
                shown.append(identity)
            if injected and identity not in current:
                current.append(identity)
            states.pop(identity, None)
            states[identity] = state
        # 活跃恢复集合有界；完整历史追踪由索引化台账保存。
        self.db.execute(f"UPDATE {table} SET injected=?,shown=?,source_states=? WHERE {where}",
                        (encode(current[-32:]), encode(shown[-64:]), encode(list(states.items())[-8:]), *key))
        # 保存准确任务下的有限展示身份，不把展示推断为知识采用。
        self.record_task_exposure(project, conversation, agent_id, items,
                                  method="hook" if injected else "mcp")

    def record_exposure(self, project, context_handle, items, expected_epoch=None, file_observations=None):
        """MCP仅登记实际返回资料；未绑定查询不猜测会话归属。"""
        from .runtime import ContractError
        if not items:
            # An empty result has no exposure to persist, but still closes the
            # account/context change window before a bound read can succeed.
            self.access_context(project, context_handle, expected_epoch=expected_epoch)
            return
        with self.transaction():
            access = self.access_context(project, context_handle, expected_epoch=expected_epoch)
            for item in items:
                if not self.db.execute("SELECT 1 FROM knowledge WHERE project=? AND id=? AND revision=?",
                    (project, item["knowledge_id"], item["revision"])).fetchone():
                    raise ContractError("unknown exposed knowledge revision")
            self._record_exposure(project, access["conversation_id"], access["agent_id"], items,
                                  file_observations=file_observations)

    def _notifications(self, project, conversation, agent_id, max_chars, workspace=None, *, file_receipts=None):
        """调用方持有事务；完整进入响应后才推进通知状态。"""
        from .runtime import ContractError, encode
        key = (project, conversation, agent_id or "")
        notes, removed = [], set()
        remaining = max(0, max_chars)
        invalid = self.db.execute("SELECT x.* FROM context_exposures x LEFT JOIN active a ON "
            "a.project=x.project AND a.id=x.knowledge_id AND a.revision=x.revision "
            "WHERE x.project=? AND x.conversation=? AND x.agent=? AND a.id IS NULL "
            "ORDER BY x.updated,x.knowledge_id LIMIT 16", key).fetchall()
        for row in invalid:
            identity = f"{row['knowledge_id']}@{row['revision']}"
            note = f"知识 {identity} 已撤销或被替换；不能依据旧版执行。"
            cost = len(note) + int(bool(notes))
            if cost > remaining:
                continue
            notes.append(note)
            remaining -= cost
            removed.add(identity)
            self.db.execute("DELETE FROM context_exposures WHERE project=? AND conversation=? AND agent=? "
                            "AND knowledge_id=? AND revision=?", (*key, row["knowledge_id"], row["revision"]))
        dirty = self.db.execute("SELECT x.* FROM context_exposures x JOIN active a ON "
            "a.project=x.project AND a.id=x.knowledge_id AND a.revision=x.revision "
            "LEFT JOIN knowledge_source_versions v ON v.project=x.project AND v.knowledge_id=x.knowledge_id "
            "AND v.revision=x.revision WHERE x.project=? AND x.conversation=? AND x.agent=? "
            "AND x.source_version<>COALESCE(v.version,0) ORDER BY x.updated,x.knowledge_id LIMIT 16", key).fetchall()
        table, where, context_key = self._context_state(project, conversation, agent_id)
        context = self.db.execute(f"SELECT * FROM {table} WHERE {where}", context_key).fetchone()
        states = dict(json.loads(context["source_states"])) if context else {}
        for row in dirty:
            try:
                item = self.read(project, row["knowledge_id"])
            except ContractError:
                continue
            state = self._source_state(item)
            identity = f"{row['knowledge_id']}@{row['revision']}"
            previous = json.loads(row["state"])
            if state != {k: v for k, v in previous.items() if k != "_files"}:
                note = (f"知识 {identity} 来源已变：health={state['health']}，"
                        f"tool_success={state['current_tool_success']}，新证据={state['problem_changed']}，"
                        f"待核实反例={state['pending_counterexample_count']}；请用 knowledge_read 核对。")
                if state["pending_counterexample_count"]:
                    note += "存在未解决反例，已暂停自动注入；不能继续依赖旧结论，需治理确认。"
                if state.get("source_caveat"):
                    note += "来源包含未恢复失败，旧正文须先复核；自动仅提供风险索引。"
                if state["maturity"] != json.loads(row["state"]).get("maturity", "candidate"):
                    note = note.replace("；请用", f"，成熟度={state['maturity']}；请用")
                cost = len(note) + int(bool(notes))
                if cost > remaining:
                    # 极小预算也交付完整的ID和复查要求，不裁断后确认送达。
                    note = (f"知识 {identity} 状态已变（{state['health']}/{state['maturity']}，"
                            f"反例{state['pending_counterexample_count']}）；执行前用 knowledge_read 核对。")
                    if state["pending_counterexample_count"]:
                        note = f"知识 {identity} 有未解决反例；暂停依赖旧结论，knowledge_read 复核。"
                    elif state.get("source_caveat"):
                        note = f"知识 {identity} 含未恢复失败来源；旧正文需 knowledge_read 复核。"
                    cost = len(note) + int(bool(notes))
                    if cost > remaining:
                        continue
                notes.append(note)
                remaining -= cost
            if "_files" in previous:
                state["_files"] = previous["_files"]
            self.db.execute("UPDATE context_exposures SET state=?,source_version=?,updated=? WHERE "
                "project=? AND conversation=? AND agent=? AND knowledge_id=? AND revision=?",
                (encode(state), item.get("source_version", 0), time.time(), *key, row["knowledge_id"], row["revision"]))
            if identity in states:
                states[identity] = state
        if context:
            self.db.execute(f"UPDATE {table} SET injected=?,shown=?,source_states=? WHERE {where}",
                (encode([i for i in json.loads(context["injected"]) if i not in removed]),
                 encode([i for i in json.loads(context["shown"]) if i not in removed]),
                 encode([(i, s) for i, s in states.items() if i not in removed]), *context_key))
        from .context_files import notifications as file_notifications
        file_budget = max(0, remaining - int(bool(notes)))
        receipts = set()
        self.db.execute("SAVEPOINT optional_formal_files")
        try:
            file_notes = file_notifications(self, project, conversation, agent_id, workspace, file_budget,
                                            receipts=receipts)
        except (sqlite3.Error, OSError, ValueError, TypeError, KeyError):
            self.db.execute("ROLLBACK TO optional_formal_files")
            self.db.execute("RELEASE optional_formal_files")
        else:
            self.db.execute("RELEASE optional_formal_files")
            notes.extend(file_notes)
            if file_receipts is not None:
                file_receipts.update(receipts)
        return notes

    def _retrieval_task(self, project, conversation, agent_id, context_handle=None):
        if not agent_id:
            return self.task(project, conversation)
        assignment = self.assignment_context(project, conversation, agent_id, context_handle)
        return self.task_snapshot(project, assignment["task_id"], assignment["task_revision"], assignment["task_write_version"]) \
            if assignment and assignment["task_id"] else None

    @staticmethod
    def _task_key(task):
        return (task["id"], task["revision"], task.get("write_version")) if task else (None, None, None)

    def _work_task_state(self, project, conversation, agent_id, context_handle, task):
        """工作索引的去重范围包括固定派发身份，不能猜同名子 Agent 的边界。"""
        state = ({"id": task["id"], "revision": task["revision"],
                  "write_version": task.get("write_version")} if task else None)
        if agent_id:
            assignment = self.assignment_context(project, conversation, agent_id, context_handle)
            if assignment:
                state = dict(state or {}, assignment_id=assignment["id"])
        return state

    @staticmethod
    def _retrieval_filters(task):
        from .runtime import METADATA_KEYS, knowledge_filters
        scope = task.get("scope", {}) if task else {}
        # 只使用明确结构字段；不把 allowed_tools 等执行范围误作知识筛选。
        source = scope.get("knowledge_filters", {})
        if not isinstance(source, dict):
            return {}
        values = {key: value for key, value in source.items() if key in METADATA_KEYS
                  and isinstance(value, str) and value.strip() and len(value) <= 500}
        return knowledge_filters(values)

    def _queue_fault(self, project, conversation, agent_id, source, epoch, raw, *, source_event_id=None,
                     _visible_response=None):
        from .event_capture import visible_tool_result
        from .runtime import clip, digest, encode
        if not source or not source.get("id") or source.get("revision") is None:
            return
        tool = str(raw.get("tool_name", "unknown"))
        if _visible_response is None:
            _visible_response = encode(visible_tool_result(raw.get("tool_response")))
        response = clip(_visible_response, 1000)
        stable = re.sub(r"\b(?:0x[0-9a-f]+|[0-9a-f]{16,}|\d{4,})\b", "#", response.lower())
        signature = digest([self._task_key(source), epoch, tool, stable])
        key = (project, conversation, agent_id or "")
        count = self.db.execute("SELECT COUNT(*) FROM context_faults WHERE project=? AND conversation=? AND agent=? "
            "AND task_id=? AND task_revision=? AND host_epoch=? AND state IN ('pending','ready')",
            (*key, source["id"], source["revision"], epoch)).fetchone()[0]
        if count >= 3:
            return
        self.db.execute("INSERT OR IGNORE INTO context_faults(project,conversation,agent,signature,task_id,task_revision,"
                        "task_write_version,host_epoch,query,tool,state,created,source_event_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (*key, signature, source["id"], source["revision"], source.get("write_version"), epoch,
             tool + " " + response, tool, "pending", time.time(), source_event_id))
        self.db.execute("DELETE FROM context_faults WHERE project=? AND conversation=? AND agent=? "
            "AND signature NOT IN (SELECT signature FROM context_faults WHERE project=? AND conversation=? AND agent=? "
            "ORDER BY created DESC LIMIT 32)", (*key, *key))

    def _context(self, project, conversation, query="", compact=False, agent_id=None, context_handle=None,
                 expected_epoch=None, tool_only=False, delivery="persistent", _phase_guard=None, _outcome=None,
                 workspace=None, raw=None, _source_event_id=None, _query_available=True, _work_refresh=None,
                 _native_user_started=None, _recall_step=None):
        if delivery not in {"persistent", "ephemeral"}:
            from .runtime import ContractError
            raise ContractError("unsupported context delivery")
        from .runtime import ContractError, clean, clip, digest, encode
        if not isinstance(_query_available, bool):
            raise ContractError("context query availability must be boolean")
        if _outcome is not None and not isinstance(_outcome, dict):
            raise ContractError("context outcome must be a dictionary")
        from .knowledge_index import normalized_query_plan, _MAX_QUERY_CHARS
        from .solution_scope import (ambiguous_solution_ids, conflicting_recipe,
                                     optional_edition_conflicts, scope_conflict)
        from .automatic_relevance import AWAITING_GOAL, GOAL_READY, automatic_query_focus, coordination_only, report_expiry
        from .knowledge_output import (_summary, _shrink_summary, automatic_source_usable,
                                       reference_status, reference_title, SCOPED_REFERENCES)
        from .work_memory import _prompt_text
        def current_prompt_available():
            return not _source_event_id or self.db.execute(
                "SELECT 1 FROM events WHERE project=? AND id=? AND outcome!='invalidated'",
                (project, _source_event_id)).fetchone() is not None

        # Only the Antigravity adapter supplies a verified user-step boundary.
        fault_since = _native_user_started if self.host == "antigravity" and delivery == "ephemeral" and not agent_id else None
        orphan_fault = None
        # 检索在写事务外进行；最终提交重新核身份、任务及上下文版本。
        reuse = (self.host == "codex" and tool_only and context_handle is None
                 and _phase_guard is None and _source_event_id is None)
        with self._recall_snapshot(project, conversation, agent_id, reuse=reuse) as cached:
            epoch = self.assert_session_epoch(expected_epoch)
            if _phase_guard:
                _phase_guard()
            if not current_prompt_available():
                return ""
            if context_handle is not None:
                self.access_context(project, context_handle, conversation, epoch)
            if cached is None:
                table, where, key = self._ensure_context(project, conversation, agent_id)
                initial = dict(self.db.execute(f"SELECT * FROM {table} WHERE {where}", key).fetchone())
            else:
                table, where, key, initial = cached
            task = self._retrieval_task(project, conversation, agent_id, context_handle)
            task_state = self._work_task_state(project, conversation, agent_id, context_handle, task)
            manifest = dict(self.db.execute("SELECT generation,revocation_epoch,source_epoch FROM projects WHERE id=?", (project,)).fetchone())
            fault = self.db.execute("SELECT * FROM context_faults WHERE project=? AND conversation=? AND agent=? "
                "AND state IN ('pending','ready') AND task_id IS ? AND task_revision IS ? "
                + ("AND task_write_version IS ? " if agent_id else "") +
                ("AND created>=? " if fault_since is not None else "") +
                "AND host_epoch=? ORDER BY created LIMIT 1",
                (project, conversation, agent_id or "", *self._task_key(task)[:2],
                 *((self._task_key(task)[2],) if agent_id else ()),
                 *((fault_since,) if fault_since is not None else ()), epoch)).fetchone()
            if (self.host == "dsh" and not agent_id and not task and not fault and raw
                    and raw.get("hook_event_name") in {"SessionStart", "UserPromptSubmit"}
                    and not (query or raw.get("prompt") or raw.get("prompt_truncated") or raw.get("prompt_chars"))):
                from .dsh import pending_orphan_fault
                orphan_fault = pending_orphan_fault(self, project, conversation, epoch)
        original_query = clean(query).strip()
        prompt = _prompt_text(original_query, for_recall=True)
        query = automatic_query_focus(prompt).strip()
        wrapper_only = bool(original_query and not query)
        if not _query_available and original_query:
            raise ContractError("unavailable context query must be empty")
        previous = initial["retrieval_signature"]
        last_query = automatic_query_focus(_prompt_text(initial["last_query"], for_recall=True))
        if coordination_only(last_query):
            last_query = ""
        goal = automatic_query_focus(task["goal"]).strip() if task else ""
        if coordination_only(goal) or _continuation_query(goal):
            goal = ""
        # AG replays a verified user step at each invocation. Only a goal
        # newly registered for that step can replace its coordination prompt.
        coordinating = coordination_only(query)
        active_goal = bool(goal and not agent_id and task["status"] == "active")
        verified_step = getattr(_work_refresh, "verified_boundary", None)
        step = verified_step or _recall_step
        replay_prefix = ""
        if coordinating and step and active_goal:
            prefix = f"{GOAL_READY}:{step}:"
            if previous.startswith(prefix):
                query, coordinating, replay_prefix = goal, False, prefix
        awaiting_goal = coordinating or (previous == AWAITING_GOAL and not wrapper_only
                                         and _continuation_query(query))
        if awaiting_goal:
            query = ""
        # Missing or partial native input cannot assert that the user meant
        # "continue". Keep real faults, task boundaries and notices independent.
        continuation = _query_available and not wrapper_only and _continuation_query(query)
        dismissed = awaiting_goal or bool(prompt.strip() and not query) or (
            previous == _DISMISSED and (not query or continuation))
        dismissal = AWAITING_GOAL if awaiting_goal and not agent_id else _DISMISSED
        if awaiting_goal and delivery == "ephemeral":
            # An unbound step may compare an existing stamp but cannot create one.
            stamp = f"{AWAITING_GOAL}:{step}:"
            dismissal = stamp if verified_step or (step and previous == stamp) else _DISMISSED
        empty_start = (not original_query and not compact and not agent_id and raw
                       and raw.get("hook_event_name") == "SessionStart"
                       and task and task["status"] != "active")
        if _query_available and not (tool_only or continuation or compact or fault_since is not None):
            # 新主题优先。宿主验证仍是同一个用户步骤时，可优先补查该步骤内的故障。
            fault = None
        # Older contexts may already contain an acknowledgement as last_query.
        # Recover the current task focus instead of recalling that generic word.
        effective = (last_query if not _continuation_query(last_query) else "") if continuation else query
        if dismissed or empty_start:
            effective = ""
        if compact and effective:
            # 恢复当前讨论焦点；旧故障继续排队到工具前置，不能抢占当前
            # 查询后再通过历史展示 ID 补回一批未经相关度核对的旧卡。
            fault = None
        if not (wrapper_only or dismissed or empty_start or effective) and goal:
            # A missing native step is not a topic switch. A new contract clears
            # last_query, but an older active goal must not displace a newer prompt.
            if _query_available or (task.get("status") == "active"
                    and (_continuation_query(last_query) or goal == last_query)):
                effective = goal
        # An explicit action without a business focus cannot select unrelated
        # recent history through the blank-query fallback. Empty startup events
        # retain their existing recovery path; source/file notices stay separate.
        focus_missing = (wrapper_only or dismissed or empty_start or
                         (bool(query) and continuation and not effective))
        # 续聊、恢复或工具前置承接报错；父任务执行轮次变化不丢同合同的经验。
        queued_fault = fault or orphan_fault
        goal_refresh = bool(tool_only and previous == GOAL_READY and active_goal
                            and effective == goal and not queued_fault)
        file_only = tool_only and not goal_refresh
        retrieval = queued_fault["query"] if queued_fault else effective
        effective_plan = normalized_query_plan(effective)
        retrieval_plan = effective_plan if retrieval == effective else normalized_query_plan(retrieval)
        active_scope = effective_plan["named_query"]
        if (queued_fault and not dismissed and not effective_plan["exact_anchors"]
                and not any(active_scope[k] for k in ("names", "editions", "symptoms"))):
            # A generic task goal supplies no competing identity. Keep the
            # explicit failure's subject, still checking all user constraints.
            active_scope = retrieval_plan["named_query"]
        filters = self._retrieval_filters(task)
        from .knowledge_applicability import project_environment, automatic_applicability, automatic_version_usable
        environment = project_environment(workspace)
        semantic_signature = self.semantic_signature(project)
        from .context_dedup import scope_key
        work_context_epoch = initial["epoch"] + int(compact)
        delivery_scope = scope_key(self, conversation, agent_id, workspace, task_state, work_context_epoch, environment)
        # 新提问或宿主 Stop 会推进执行版本。仅活动主任务的普通检索可跨越此边界；
        # 只复用引用，提交时仍核对完整写入版本、来源与撤销状态。
        reuse_across_turns = bool(task and task["status"] == "active" and not agent_id and not queued_fault)
        recall_scope = delivery_scope if reuse_across_turns else self._task_key(task)
        if fault:
            # 已排队的故障只因知识、来源、模型或任务变化重查，预算只影响展示。
            fault_result_signature = digest([retrieval_plan, filters, self._task_key(task),
                                             manifest, epoch, semantic_signature, environment])
        signature = digest([retrieval_plan, filters, recall_scope, manifest,
                            epoch, self.config["injection_max_chars"], semantic_signature, environment])
        focus = transition = None
        if (active_goal and not queued_fault and not file_only
                and effective == goal == task["goal"].strip()
                and len(effective_plan["exact_anchors"]) in (1, 2)
                and task.get("scope", {}).get("knowledge_filters", {}) == filters):
            from . import task_focus
            focus = task_focus.task_focus(goal, effective_plan)
            if focus:
                signature = digest([signature, "task-focus-v2", focus])
            if (_query_available and not filters and (raw or {}).get("source") != "clear"
                    and (compact or goal_refresh or query == goal)):
                transition = task_focus.stage_transition(goal, effective_plan, focus)
        # An ephemeral host can alternate between a verified prompt and no
        # input. Keep strict retrieval stable. A missing first prompt defers
        # only the optional probe until the same goal is verified.
        previous_signature = previous.removeprefix(replay_prefix)
        allow_focus = bool(focus and _query_available and (raw or {}).get("source") != "clear")
        resume_focus = False
        if focus and previous_signature == "await-input:" + signature:
            previous_signature = signature
            resume_focus = allow_focus
        # 跨短时Hook进程保留重试冷却，不将临时嵌入失败永久缓存成无结果。
        if reuse_across_turns and previous_signature.startswith("partial:"):
            if previous_signature == "partial:" + digest([signature, self._task_key(task)]):
                previous_signature = signature
        retry_at = 0.0
        if previous_signature.startswith("retry:"):
            parts = previous_signature.split(":", 2)
            if len(parts) == 3:
                try:
                    retry_at = float(parts[1])
                    previous_signature = parts[2]
                except ValueError:
                    pass
        cooling = signature == previous_signature and retry_at > time.time()
        should_search = bool(retrieval.strip()) and not cooling and (
            compact or signature != previous_signature or bool(retry_at))
        fault_refs = json.loads(fault["results"]) if fault else []
        if fault:
            stale_results = any(ref.get("retrieval_signature") != fault_result_signature for ref in fault_refs)
            should_search = (fault["state"] == "pending" or stale_results) and not cooling
        elif file_only:
            should_search = False
        search_result = self.search(project, retrieval, filters=filters, _automatic=True,
                                    _environment=environment) if should_search else {}
        items = search_result.get("items", [])
        retryable = bool(search_result.get("retrieval", {}).get("retryable", False))
        if fault and fault["state"] == "ready" and not should_search:
            for ref in fault_refs:
                try:
                    item = self.read(project, ref["knowledge_id"])
                except ContractError:
                    continue
                if item["revision"] == ref["revision"]:
                    item["match"] = ref.get("match", {})
                    items.append(item)
        cached_focus = None
        if not should_search and not tool_only and signature == previous_signature:
            for ref in json.loads(initial["retrieval_refs"]):
                if ref.get("match") == {"task_focus": True}:
                    # An index must never be rehydrated as a regular summary.
                    if delivery == "ephemeral":
                        cached_focus = ref
                    continue
                try:
                    item = self.read(project, ref["knowledge_id"])
                except ContractError:
                    continue
                if item["revision"] == ref["revision"]:
                    item["match"] = ref.get("match", {})
                    items.append(item)
        supplement = None
        diagnostics = search_result.get("recall_diagnostics", {})
        if (allow_focus and (should_search or cached_focus or resume_focus) and not retryable and not cooling
                and not diagnostics.get("scan_limit_reached") and not diagnostics.get("unreadable_records")
                and not search_result.get("retrieval", {}).get("scan_truncated")):
            try:
                supplement = task_focus.propose(self, project, focus, items, filters, cached_focus)
            except (sqlite3.Error, OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
                pass  # Optional discovery cannot interrupt the strict result.
        # 压缩后的恢复也依据当前有效查询重新召回。历史展示身份只用于
        # 失效通知，不能绕过相关度门槛把无关旧卡重新塞回当前上下文。
        work_settings = self.config.get("work_memory", {})
        work_items = []
        progress_option = None
        previous_facts = {}
        candidate_items = []
        candidate_context_failed = False
        work_context_failed = False
        from .work_notice_delivery import FileNoticeGate, outside_workspace_only
        work_notices = FileNoticeGate(self, project, conversation, agent_id, delivery_scope, delivery,
                                      workspace=workspace,
                                      fresh_query=(query if _query_available and not continuation else ""))
        if (work_settings.get("enabled", True) and work_settings.get("automatic_context", True)
                and work_settings.get("max_context_chars", 600)):
            # 文件触发独立于故障队列；工作历史只给索引，不能转成解法或执行许可。
            # 在写事务外召回，最终只登记完整进入共享预算的卡片。
            fault_work = fault is not None and fault_since is not None
            work_focus = retrieval if fault_work else effective
            work_plan = retrieval_plan if fault_work else effective_plan
            work_query = ("" if file_only or (self.host == "antigravity" and delivery == "ephemeral"
                                              and not query.strip() and not fault_work) else work_focus)
            stage = None
            if (active_goal and (compact or delivery == "ephemeral" or query == goal) and _query_available
                    and not queued_fault and not fault_work and not tool_only and not filters
                    and (raw or {}).get("source") != "clear" and work_plan["automatic_safe"]
                    and work_query == goal == task["goal"].strip()):
                from .compact_progress import recovery_stage
                stage = recovery_stage(goal)
            try:
                if (not focus_missing or (file_only and awaiting_goal)) and (
                        work_plan["automatic_safe"] or not work_query or (compact and not tool_only)):
                    work_items = self.work_context_items(
                        project, conversation, query=work_query, workspace=workspace, raw=raw,
                        agent_id=agent_id, limit=work_settings.get("max_items", 3),
                        task_state=task_state, delivery=delivery, compact=compact,
                        context_epoch=work_context_epoch, file_only=file_only,
                        exclude_event_id=_source_event_id,
                        allow_unfocused_history=_query_available or bool(effective.strip()),
                        handoff_only=bool(work_query and not work_plan["automatic_safe"]),
                        conclusion_max_chars=240, applicability_query=work_focus, _notice_gate=work_notices,
                        _transition=transition if work_query else None, _recovery_stage=stage)
                    if (compact and active_goal and not queued_fault and not tool_only and not file_only
                            and work_query.strip() and work_plan["automatic_safe"]):
                        from .compact_progress import prior_references, recent_write
                        if len(work_items) >= 2:
                            progress_option = recent_write(self, project, conversation, task, workspace,
                                                           work_items, _source_event_id)
                        elif (not work_items and items and delivery == "persistent" and effective == last_query
                                and _query_available and not retryable and not cooling
                                and work_settings.get("max_items", 3) > 0):
                            previous_facts = prior_references(self, project, conversation, task_state,
                                                              workspace, initial, environment)
                            if previous_facts:
                                progress_option = recent_write(self, project, conversation, task, workspace,
                                    work_items, _source_event_id, references=previous_facts)
                else:
                    # Safety/expiry notices stay independent of optional recall.
                    work_items = self.work_exposure_updates(project, conversation, agent_id, workspace=workspace,
                                                            _notice_gate=work_notices, _focus_query=work_focus,
                                                            context_epoch=work_context_epoch)
            except ContractError:
                # 身份与任务契约失败仍必须由主上下文拒绝，不能当作派生索引故障。
                raise
            except (sqlite3.Error, OSError, ValueError, TypeError, KeyError):
                work_context_failed = True
        if (context_handle and not tool_only and effective.strip() and (not agent_id or task)
                and effective_plan["automatic_safe"] and len(effective) <= 30000):
            from .candidate_references import search as candidate_search
            try:
                if _phase_guard:
                    _phase_guard()
                found = candidate_search(self, project, effective, limit=1, context_handle=context_handle,
                                         delivery=delivery, context_epoch=work_context_epoch, task_state=task_state,
                                         compact=compact, filters=filters, workspace=workspace)
                candidate_items = found.get("items", []) if isinstance(found, dict) else found
            except ContractError:
                raise
            except (sqlite3.Error, OSError, ValueError, TypeError, KeyError):
                candidate_context_failed = True
        if project_environment(workspace) != environment:
            raise ContractError("context_changed: project version changed during retrieval")
        with self.transaction():
            self.assert_session_epoch(epoch)
            if _phase_guard:
                _phase_guard()
            if not current_prompt_available():
                return ""
            if context_handle is not None:
                self.access_context(project, context_handle, conversation, epoch)
            current_task = self._retrieval_task(project, conversation, agent_id, context_handle)
            row = dict(self.db.execute(f"SELECT * FROM {table} WHERE {where}", key).fetchone())
            if self._task_key(current_task) != self._task_key(task) or row["epoch"] != initial["epoch"]:
                raise ContractError("context_changed: retrieve again for the current task")
            if (goal_refresh and row["last_query"] == effective[:_MAX_QUERY_CHARS + 1]
                    and row["retrieval_signature"] == signature):
                # Another tool won the same one-shot refresh. Keep this tool's
                # file checks and risk notices, but do not redeliver the goal.
                items, should_search, file_only = [], False, True
            elif row["last_query"] != initial["last_query"] or row["retrieval_signature"] != previous:
                raise ContractError("context_changed: retrieve again for the current task")
            if orphan_fault and not pending_orphan_fault(
                    self, project, conversation, epoch, signature=orphan_fault["signature"]):
                # A correction may commit while retrieval runs outside this
                # transaction. Drop its matches before recording any exposures.
                orphan_fault = None
                items, search_result = [], {}
                should_search = cooling = retryable = False
                retrieval = effective
            budget, lines = self.config["injection_max_chars"], []
            if context_handle and not tool_only:
                lines.append(f"[Agent Learning] context_handle={context_handle}; host_epoch={epoch}")
            def remaining():
                return budget - len("\n".join(lines)) - int(bool(lines))
            file_receipts = set()
            lines.extend(self._notifications(project, conversation, agent_id, remaining(), workspace=workspace,
                                             file_receipts=file_receipts))
            if context_handle:
                from .candidate_references import notifications, ack_notifications
                self.db.execute("SAVEPOINT candidate_notifications")
                notice_start = len(lines)
                try:
                    complete_notices = []
                    for notice in notifications(self, project, context_handle, workspace=workspace):
                        text = notice["text"]
                        if len(text) <= remaining():
                            lines.append(text)
                            complete_notices.append(notice)
                    if complete_notices:
                        ack_notifications(self, project, context_handle, complete_notices, workspace=workspace)
                except ContractError:
                    self.db.execute("ROLLBACK TO candidate_notifications")
                    self.db.execute("RELEASE candidate_notifications")
                    raise
                except (sqlite3.Error, OSError, ValueError, TypeError, KeyError):
                    self.db.execute("ROLLBACK TO candidate_notifications")
                    del lines[notice_start:]
                    candidate_context_failed = True
                    self.db.execute("RELEASE candidate_notifications")
                else:
                    self.db.execute("RELEASE candidate_notifications")
            def append_complete(note):
                if len(note) <= remaining():
                    lines.append(note)
            goal_line = None
            if not tool_only:
                if agent_id:
                    append_complete("子 Agent 继承固定任务边界；session_context 可读取任务，不能覆盖父任务。")
                if task:
                    task_start = len(lines)
                    append_complete(f"[Agent Learning] task={task['id']} revision={task['revision']} write_version={task.get('write_version', 'unknown')} status={task['status']}; 当前要求优先，任务上报不签发权限。")
                    if (len(lines) > task_start and compact and active_goal and not queued_fault
                            and (raw or {}).get("source") != "clear" and effective_plan["automatic_safe"]
                            and effective == goal == task["goal"].strip() and len(goal) <= 180):
                        goal_line = len(lines)
                if self.config["enforce_task_policy"]:
                    append_complete("执行保护：" + self.execution_status(project, conversation)["reason"])
            # After a mid-turn reload Codex may deliver only tool events.
            # Repeat an existing binding only on a trusted root Hook. Never
            # infer a chat from the workspace, create a prompt or resume work.
            native_pre = (self.host == "codex" and tool_only and not agent_id and not context_handle
                          and _parent_tool_receipt(raw, conversation))
            unbound_lookup = native_pre and raw["tool_name"] == "mcp__agent_learning__session_context"
            inactive = not task or task["status"] != "active"
            if not agent_id and (inactive or unbound_lookup):
                # A prompt cannot establish a task contract. Give conditional
                # advice once per actual boundary, never reassign old evidence.
                notice_key = digest([self.host, self.host_instance, epoch, work_context_epoch,
                    self._task_key(task)[:2], task["status"] if task else None,
                    task.get("execution_epoch") if task else None])
                # A prior registration reminder must not suppress a later
                # explicit rebind. A relay covers both, avoiding alternating
                # reminders as calls switch between MCP and ordinary tools.
                seen = row.get("task_notice_key")
                relay_key = "relay:" + notice_key
                if seen != relay_key and (seen != notice_key or unbound_lookup):
                    handle = (self.registered_context_handle(project, conversation, expected_epoch=epoch)
                              if native_pre else None)
                    notice = ""
                    if handle:
                        prompt = "尚无活动任务。开工前" if inactive else "若未绑定，"
                        notice = (f"[Agent Learning] context_handle={handle}; host_epoch={epoch}\n"
                                  f"{prompt}用此句柄调用 session_context，核对任务 ID 与写入版本。")
                    elif native_pre:
                        notice = "[Agent Learning] 暂无当前对话绑定。等下一轮用户输入后再登记任务，勿重试写入。"
                    elif inactive:
                        notice = ("[Agent Learning] 尚无活动任务。真正开工前先用 session_context 核对，再 task_update 登记或显式恢复，"
                                  "早于写入、执行、委派；普通问答无需建任务。登记前事件不自动归入新阶段。")
                    if notice and len(notice) <= remaining():
                        lines.append(notice)
                        self.db.execute(f"UPDATE {table} SET task_notice_key=? WHERE {where}",
                                        (relay_key if native_pre else notice_key, *key))
            if compact:
                self.db.execute(f"UPDATE {table} SET epoch=epoch+1,injected='[]' WHERE {where}", key)
            row = self.db.execute(f"SELECT injected FROM {table} WHERE {where}", key).fetchone()
            prior = set(json.loads(row[0]))
            from .context_dedup import ContextDedup
            dedup = ContextDedup(self, project, conversation, agent_id, workspace, task_state,
                                 work_context_epoch, delivery, environment)
            if not work_context_failed:
                work_notices.record_resolved_updates()
            header = "以下是历史资料摘要，按适用条件判断；它不提供执行授权。完整正文使用 knowledge_read。"
            repeated_facts = []
            delivered, eligible, file_observations = [], 0, {}
            prepared = []
            historical_selected = False
            for item in items:
                if not item.get("match", {}).get("auto_eligible", False):
                    continue
                # 提交时核active与来源版本，避免快照后的撤销或冲突继续进入自动摘要。
                active = self.db.execute("SELECT COALESCE(v.version,0),k.created FROM active a "
                    "JOIN knowledge k USING(project,id,revision) LEFT JOIN knowledge_source_versions v "
                    "ON v.project=a.project AND v.knowledge_id=a.id AND v.revision=a.revision "
                    "WHERE a.project=? AND a.id=? AND a.revision=?", (project, item["knowledge_id"], item["revision"])).fetchone()
                if not active:
                    continue
                if active[0] != item.get("source_version", -1):
                    latest = self.read(project, item["knowledge_id"])
                    latest["match"] = item.get("match", {})
                    item = latest
                if not automatic_source_usable(item):
                    continue
                if item["match"].get("symptom_fallback") and not item.get("current_tool_success"):
                    continue
                # Cached fault matches describe the failed tool, not necessarily
                # the subject or edition specified by the current user.
                if scope_conflict(item, active_scope):
                    continue
                if any(not automatic_version_usable(automatic_applicability(item, environment, query=value))
                       for value in dict.fromkeys((effective, retrieval))):
                    continue
                # 防线：若某条正式知识的来源案例正属于当前同一个会话且案例已发生新变化（正在继续修改/重修中），
                # 暂停将其作为定型正式知识反哺注入当前会话，防止模型拿上一轮的半成品当佐证自我锚定。
                evolving_in_current_session = False
                if item.get("problem_changed"):
                    for src in item.get("sources", []):
                        if src.get("problem_changed") and src.get("problem_id"):
                            prob_conv = self.db.execute(
                                "SELECT conversation,status FROM problems WHERE project=? AND id=?",
                                (project, src["problem_id"]),
                            ).fetchone()
                            if prob_conv and prob_conv["conversation"] == conversation and prob_conv["status"] == "pending":
                                evolving_in_current_session = True
                                break
                if evolving_in_current_session:
                    continue
                from .work_files import knowledge_file_observation, file_observation_state
                observation = knowledge_file_observation(self, project, item, workspace)
                file_state = file_observation_state(observation)
                until = report_expiry(item, active["created"], evidence=item["evidence"])
                recheck = reference_status({**item, **file_state}, report_until=until)
                if not recheck and item.get("match", {}).get("stage_background"):
                    recheck = "historical_scope"
                if recheck in SCOPED_REFERENCES:
                    # One optional historical index per recall. Existing source
                    # and file risk notifications do not use this allowance.
                    if historical_selected:
                        continue
                    historical_selected = True
                prepared.append((item, observation, file_state, recheck))
            # File freshness is checkout-local and cannot be cached in the shared
            # search index. Revalidate cached results and rank once before fitting
            # cards and recording any display or fault receipts.
            prepared.sort(key=lambda entry: entry[3] is not None)
            # Retain the competing revisions for the next relevance check.
            # Only the filtered subset below is eligible for delivery receipts.
            recalled = [entry[0] for entry in prepared]
            current_solutions = [item for item, _, _, recheck in prepared if not recheck]
            # Resolve weak matches before exposure dedup. A repeat must not
            # silently pick another table just because the best card was seen.
            if len(prepared) > 1:
                ambiguous = ambiguous_solution_ids(recalled, active_scope)
                prepared = [entry for entry in prepared if entry[0]["knowledge_id"] not in ambiguous]
                if len(prepared) > 1:
                    prepared = [entry for entry in prepared if not entry[0]["match"].get("symptom_fallback")]
            items = [entry[0] for entry in prepared]
            for item, observation, file_state, recheck in prepared:
                identity = f"{item['knowledge_id']}@{item['revision']}"
                eligible += 1
                available = remaining() - (len(header) + 1 if not delivered else 0)
                from .source_caveats import context_caveat
                caveat = context_caveat(item)
                card = {"knowledge_id": item["knowledge_id"], "revision": item["revision"],
                        "title": clip(item["title"], 100), "content_summary": _summary(item, 500),
                        "applicability": item["applicability"], "limitations": item["limitations"],
                        "category": item["category"], "knowledge_kind": item["knowledge_kind"],
                        "validation_level": item["validation_level"], "source_health": item["source_health"],
                        "knowledge_tier": item.get("knowledge_tier", "source_reference"),
                        "maturity": item.get("maturity", "candidate"),
                        "current_tool_success": item["current_tool_success"], "problem_changed": item.get("problem_changed", False),
                        "summary_only": True}
                if caveat:
                    card["source_caveat"] = caveat
                card.update(file_state)
                if item.get("metadata"):
                    card["metadata"] = {k: clip(v, 60) for k, v in item["metadata"].items()}
                if item.get("match"):
                    # Ephemeral context must stand alone. Only omit the search
                    # explanation on a verified repeat, never the actual limits.
                    if not (delivery == "ephemeral" and not should_search and not queued_fault
                            and signature == previous_signature and identity in prior and not recheck):
                        card["matched_terms"] = item["match"]["matched_terms"][:6]
                    if item["match"].get("method") in {"semantic", "hybrid"}:
                        card["retrieval_method"] = item["match"]["method"]
                        card["semantic_score"] = item["match"].get("semantic_score")
                if recheck:
                    # A title or an applicability note can carry the stale claim too.
                    card.update(title=reference_title(recheck), content_summary="", read_required=True,
                                reference_status=recheck)
                    for field in ("applicability", "limitations", "metadata"):
                        card.pop(field, None)
                    if recheck == "historical_scope":
                        for field in ("matched_terms", "category", "knowledge_kind", "problem_changed",
                                      "current_tool_success", "retrieval_method", "semantic_score"):
                            card.pop(field, None)
                for field in ("content_summary", "title"):
                    while len(encode(card)) > available and len(card[field]) > 24:
                        limit = max(24, len(card[field]) // 2)
                        card[field] = (_shrink_summary(item, card[field], limit)
                                       if field == "content_summary" else clip(card[field], limit))
                if not card["content_summary"] and item.get("content"):
                    card["read_required"] = True
                if len(encode(card)) > available:
                    # 不裁掉适用/限制后继续展示可执行摘要；退回仅标识卡。
                    card = {"knowledge_id": item["knowledge_id"], "revision": item["revision"],
                            "title": clip(item["title"], 60), "summary_only": True,
                            "read_required": True, "source_health": item["source_health"],
                            "validation_level": item.get("validation_level", "reported"),
                            "knowledge_tier": item.get("knowledge_tier", "source_reference"),
                            "maturity": item.get("maturity", "candidate")}
                    card.update(file_state)
                    if recheck:
                        card.update(title=reference_title(recheck), reference_status=recheck)
                    if caveat:
                        card["source_caveat"] = caveat
                    # Tiny budgets retain identity, source risk and the evidence
                    # tier before optional display labels. Never truncate JSON.
                    for optional in ("title", "maturity"):
                        if len(encode(card)) > available:
                            card.pop(optional, None)
                same_file_notice = bool(recheck == "file_recheck" and observation and
                    (item["knowledge_id"], item["revision"], observation["checkout"], observation["version"]) in file_receipts)
                if not same_file_notice and len(encode(card)) > available:
                    continue
                delivery_entry = dedup.prepare("formal", item, card)
                if same_file_notice:
                    # The rendered notice already gives the exact revision and file risk.
                    # Cache only this index-level coverage, not the underlying text.
                    dedup.record(delivery_entry)
                    prior.add(identity)
                    eligible -= 1
                    continue
                if dedup.repeated(delivery_entry):
                    # An equivalent card is already present. Do not fabricate
                    # an exposure/adoption for the hidden alias or leave a fault
                    # retry pending solely because that alias was omitted.
                    prior.add(identity)
                    eligible -= 1
                    continue
                if not delivered:
                    header_position = len(lines)
                    lines.append(header)
                if previous_facts:
                    from .compact_progress import repeated_reference
                    if repeated_reference(previous_facts, delivery_entry, card):
                        repeated_facts.append(card)
                lines.append(encode(card))
                delivered.append(item)
                file_observations[identity] = observation
                dedup.record(delivery_entry)
                prior.add(identity)
                if len(delivered) == 3:
                    break
            facts_only = bool(delivered and len(previous_facts) == len(repeated_facts) == len(delivered) == len(items))
            if facts_only:
                lines[header_position] = "压缩恢复的历史陈述，不代表本轮进展。按适用条件核对，不提供执行授权。"
                for offset, card in enumerate(repeated_facts, header_position + 1):
                    card.pop("matched_terms", None)
                    lines[offset] = encode(card)
            new_delivered = [item for item in delivered
                             if f"{item['knowledge_id']}@{item['revision']}" not in json.loads(row[0])]
            self._record_exposure(project, conversation, agent_id, delivered, injected=True,
                                  file_observations=file_observations)
            formal_end = len(lines)
            # Candidate references and work history use one optional pool. A
            # candidate fault must not remove formal cards or task boundaries.
            optional_budget = min(max(0, remaining()), work_settings.get("max_context_chars", 600))
            from .work_notice_delivery import pending_source_risk
            validated, notices, progress_card = [], None, None
            withheld = set()
            if work_items or (facts_only and progress_option and optional_budget and not candidate_items):
                self.db.execute("SAVEPOINT optional_work_validation")
                try:
                    notices = FileNoticeGate(self, project, conversation, agent_id, dedup.scope, delivery,
                                             workspace=workspace)
                    # Refresh once in the final transaction. The same objects
                    # drive priority and rendering; recall snapshots cannot
                    # reserve budget or acknowledge a source warning.
                    if work_items:
                        validated = self.work_validate_items(project, work_items, workspace=workspace,
                            conclusion_max_chars=240, applicability_query=effective, _notice_gate=notices)
                    else:
                        # Nothing is displaced. Only an exact repeat of reported
                        # facts can add a single, current-task file index here.
                        from .compact_progress import recovery_index
                        option = recovery_index(self, project, conversation, current_task, progress_option,
                                                workspace, effective, notices)
                        if option:
                            validated, progress_card = [option[0]], option[1]
                    validated.sort(key=lambda item: not pending_source_risk(item))
                    withheld = optional_edition_conflicts(current_solutions, validated, effective)
                except ContractError:
                    self.db.execute("ROLLBACK TO optional_work_validation")
                    self.db.execute("RELEASE optional_work_validation")
                    raise
                except (sqlite3.Error, OSError, ValueError, TypeError, KeyError):
                    self.db.execute("ROLLBACK TO optional_work_validation")
                    self.db.execute("RELEASE optional_work_validation")
                    validated = []
                    work_context_failed = True
                else:
                    self.db.execute("RELEASE optional_work_validation")
            candidate_delivered, candidate_used = [], 0
            # Already displayed source-validity risks use the existing optional
            # pool before a new reference. An unfitting warning stays pending.
            if candidate_items and context_handle and not any(pending_source_risk(item) for item in validated):
                from .candidate_references import revalidate, record_exposure
                from .candidate_reference_context import card
                self.db.execute("SAVEPOINT optional_candidate_context")
                candidate_start = len(lines)
                candidate_coverage = list(dedup.entries)
                candidate_pending = list(dedup.pending)
                try:
                    for selected in candidate_items[:1]:
                        item = revalidate(self, project, selected, context_handle=context_handle,
                                          workspace=workspace, query=effective)
                        if not item:
                            continue
                        if validated:
                            # A historical pointer is expendable. A validated
                            # next step must still fit in the shared work pool.
                            from .work_handoff import needs_recovery
                            if (compact and item.get("reference_status") == "historical_scope"
                                    and any(work.get("reference_role") == "task_handoff"
                                            and needs_recovery(work.get("summary")) for work in validated)):
                                continue
                            withheld = optional_edition_conflicts(current_solutions, validated, effective, item)
                            if ("candidate", item["candidate_id"]) in withheld:
                                continue
                        note = card(item, max_chars=min(400, optional_budget, max(0, remaining())))
                        if note is None:
                            continue
                        candidate_card = json.loads(note[note.index("{"):])
                        delivery_entry = dedup.prepare("candidate", item, candidate_card)
                        if dedup.repeated(delivery_entry):
                            continue
                        if not record_exposure(self, project, context_handle, item, delivery=delivery,
                                               context_epoch=work_context_epoch, task_state=task_state, method="hook", workspace=workspace):
                            continue
                        lines.append(note)
                        candidate_used += len(note) + 1
                        candidate_delivered.append(item)
                        dedup.record(delivery_entry)
                except ContractError:
                    dedup.entries = candidate_coverage
                    dedup.pending = candidate_pending
                    self.db.execute("ROLLBACK TO optional_candidate_context")
                    self.db.execute("RELEASE optional_candidate_context")
                    raise
                except (sqlite3.Error, OSError, ValueError, TypeError, KeyError):
                    dedup.entries = candidate_coverage
                    dedup.pending = candidate_pending
                    self.db.execute("ROLLBACK TO optional_candidate_context")
                    del lines[candidate_start:]
                    candidate_delivered, candidate_used = [], 0
                    candidate_context_failed = True
                    self.db.execute("RELEASE optional_candidate_context")
                else:
                    self.db.execute("RELEASE optional_candidate_context")
            work_delivered = []
            if validated:
                work_line_start = len(lines)
                self.db.execute("SAVEPOINT optional_work_context")
                work_coverage = list(dedup.entries)
                work_pending = list(dedup.pending)
                try:
                    work_header = "工作历史索引（非正式解法/执行授权；仅相关且索引不足时用 work_memory_read）："
                    # 正式知识、完整失效提醒及任务边界已优先分配预算。工作历史只能使用
                    # 剩余空间，并共享 injection_max_chars，不额外叠加一个注入预算。
                    work_budget = min(remaining(), max(0, optional_budget - candidate_used))
                    work_used = 0
                    conclusion_used = False
                    summary_gap_included = False
                    from .antigravity_work_context import observed_tool_failure
                    from .work_memory import _work_file_risk
                    from .work_notice_delivery import (file_notice, join_recheck, join_reports, recheck_identity,
                                                       protocol_only_file_summary, visible_exposures,
                                                       file_state_key, visible_file_keys)
                    for work_item in notices.pending_groups(validated):
                        source_risk = pending_source_risk(work_item)
                        from .candidate_reference_context import suppress_work
                        changed_work = bool(work_item.get("source_changed") or work_item.get("file_state_changed"))
                        if (not source_risk and suppress_work(self, project, work_item, [*delivered, *candidate_delivered])
                                and (not changed_work or work_item.get("candidate_reference_risk"))):
                            continue
                        handoff = work_item.get("reference_role") == "task_handoff"
                        file_recheck = _work_file_risk(work_item)
                        if (not (source_risk or changed_work or file_recheck or handoff)
                                and (("work", work_item["memory_id"]) in withheld or current_solutions
                                     and conflicting_recipe(work_item, current_solutions, effective))):
                            continue
                        from .compact_titles import compact_title
                        stage_title = (work_item.get("type") == "public_summary" and (compact or delivery == "ephemeral")
                                       and not (source_risk or changed_work or file_recheck))
                        heading = compact_title(work_item, 50) if stage_title else clip(work_item.get("title", ""), 50)
                        card = {"memory_id": work_item["memory_id"], "revision": work_item["revision"],
                                "title": heading,
                                "summary": clip(work_item.get("summary", ""), 160 if handoff else 80),
                                "state": work_item.get("state", "reported"),
                                "validation_level": work_item.get("validation_level", "reported"),
                                "read_required": True}
                        coverage = work_item.get("coverage")
                        coverage = coverage if isinstance(coverage, dict) else {}
                        partial_source = coverage.get("truncated") or coverage.get("full_original_available") is False
                        preserve_coverage = self.host == "antigravity" and observed_tool_failure(work_item) and partial_source
                        if preserve_coverage:
                            card["source_coverage"] = "partial"
                        expanded = (work_item.get("_conclusion_preview")
                                    if not conclusion_used and not handoff and not changed_work and not file_recheck else None)
                        if expanded:
                            card["summary"] = expanded
                        elif work_item.get("_guarded_stage") and not card["summary"]:
                            card.pop("summary")
                        if handoff:
                            card["reference_role"] = "task_handoff"
                        if work_item.get("_file_receipt_preview"):
                            # Keep incomplete sources available without replaying
                            # their low-information acknowledgement as a result.
                            card.pop("summary", None)
                            card["title"] = "文件修改索引"
                            expanded = None
                            if partial_source:
                                card["source_coverage"] = "partial"
                            elif coverage.get("full_original_available") is not True:
                                card["source_coverage"] = "unknown"
                        if protocol_only_file_summary(work_item):
                            card.pop("summary", None)
                        if work_item.get("completion", "complete") != "complete":
                            card["completion"] = work_item["completion"]
                        if work_item.get("task_binding_known") is False:
                            card["task_binding_known"] = False
                        if work_item.get("task_affinity") == "context_only":
                            card["task_affinity"] = "context_only"
                        if work_item.get("source_changed"):
                            card["source_changed"] = True
                        if work_item.get("file_state_changed"):
                            card["file_state_changed"] = True
                        if work_item.get("file_state_metadata_changed"):
                            card["file_version_changed"] = True
                        if work_item.get("file_state_unverified"):
                            card["source_files_unverified"] = True
                        if changed_work:
                            # A risk update survives duplicate-body suppression,
                            # without replaying the stale statement as advice.
                            card.pop("summary", None)
                            card["title"] = "关联来源或文件状态变化"
                            card["reference_role"] = "source_update"
                            card["recheck"] = "来源或文件已变，使用前重新核对。"
                            if work_item.get("file_state_unverified") and not work_item.get("source_changed"):
                                if outside_workspace_only(work_item):
                                    card["title"] = "关联文件在当前工作树范围外"
                                    card["recheck"] = "引用前核对原工作树，文件是否存在未知。"
                                else:
                                    card["title"] = "关联文件当前无法核实"
                                    card["recheck"] = "文件无法核实，先重新核对可用性和范围。"
                            elif (work_item.get("file_state_changed") and not work_item.get("source_changed")
                                  and not work_item.get("file_state_metadata_changed")):
                                card["title"] = "关联文件观察状态变化"
                                card["recheck"] = "重新核对当前文件与来源。"
                            if (file_notice(work_item) and all(member.get("_file_receipt_only")
                                    for member in work_item.get("_notice_members", [work_item]))):
                                card["read_required"] = False
                                card["title"] = "关联文件版本变化"
                                card["recheck"] = "使用前核对当前文件。"
                            if work_item.get("published_knowledge_risk"):
                                card["published_knowledge_risk"] = work_item["published_knowledge_risk"][:1]
                                if any(risk.get("reason", "").startswith("publication_")
                                       for risk in work_item["published_knowledge_risk"]):
                                    card["recheck"] = "先核对同源知识的发布状态。"
                                else:
                                    card["recheck"] = "同源结论有争议或已失效，先核对治理状态。"
                            members = work_item.get("_notice_members", [])
                            if len(members) > 1:
                                card["related_memories"] = [{"memory_id": member["memory_id"],
                                                             "revision": member["revision"]}
                                                            for member in members[1:]]
                        elif file_recheck and not protocol_only_file_summary(work_item) and not work_item.get("_file_receipt_preview"):
                            card.pop("summary", None)
                            card.update(title="历史文件资料，需复核", reference_status="file_recheck")
                        elif work_item.get("reference_status") == "historical":
                            card.pop("summary", None)
                            card["reference_status"] = "historical"
                        files = work_item.get("files", [])
                        if (work_item.get("file_observation", {}).get("reason") == "file_identity_unavailable"
                                and not work_item.get("_changed_file_paths") and not work_item.get("source_changed")):
                            # Other, verified files on this partial receipt are
                            # not the files whose checkout identity is missing.
                            files = []
                            card.update(title="旧记录的部分文件缺少工作树标识", read_required=True,
                                        recheck="仅在引用时核对文件范围，无关可跳过。")
                        if work_item.get("file_state_changed") and work_item.get("_changed_file_paths"):
                            # A source update describes this delivery transition,
                            # including scope loss/restoration. A companion's
                            # old capture drift cannot select or label this card.
                            changed_paths = set(work_item.get("_changed_file_paths", work_item["file_state"]))
                            files = [file for file in files if file_state_key(file, work_item.get("file_state")) in changed_paths]
                            if len(work_item.get("_notice_members", ())) > 1:
                                # Keep a real transition of the leading ID even if the
                                # budget later drops every other member and path.
                                leading = work_item["_notice_members"][0]["_changed_file_paths"]
                                files.sort(key=lambda file: file_state_key(file, work_item["file_state"]) not in leading)
                        if files:
                            if any(file.get("version_unverified") is True for file in files if isinstance(file, dict)):
                                card["source_files_unverified"] = True
                            if not changed_work and any(file.get("version_changed") is True for file in files if isinstance(file, dict)):
                                card["file_version_changed"] = True
                            metadata_changed = set(work_item.get("_metadata_changed_file_paths", ()))
                            card["files"] = [{"path": (file.get("relative_path", "") if file_notice(work_item)
                                                       else clip(file.get("relative_path", ""), 100)),
                                              "relation": file.get("relation", "observed_target"),
                                              "version_changed": (file_state_key(file, work_item.get("file_state")) in metadata_changed
                                                                  if changed_work else file.get("version_changed", "unknown")),
                                              **({"version_unverified": True} if file.get("version_unverified") is True else {}),
                                              **({"checkout_key": file["checkout_key"]}
                                                 if file_state_key(file, work_item.get("file_state")) != file.get("relative_path", "") else {})}
                                             for file in files[:2] if isinstance(file, dict)]
                        if changed_work:
                            card = notices.concise_write_notice(work_item, card)
                        # The whole recorded user summary fits. This is a display
                        # hint, never a work_memory_read receipt or authorization.
                        request_label = work_item.get("_complete_request_label")
                        if request_label and card.get("summary") == work_item["summary"]:
                            card.update(title=request_label, read_required=False)
                        shortened_conclusion = False
                        if _work_refresh is not None and (not fault or work_item.get("state") != "failed"):
                            shortened = _work_refresh.shorten(dedup.scope, work_item, card)
                            if shortened is None:
                                continue
                            if shortened is not card:
                                # Give an already-delivered card's lookup index a chance to fit.
                                shortened_conclusion = bool(expanded and card.get("summary") == expanded)
                                card = shortened
                        if progress_card is not None:
                            card = progress_card
                        recheck_key = recheck_identity(work_item, card, group_gaps=delivery == "persistent")
                        if recheck_key and recheck_key[0] == "identity_with_change":
                            # The single changed path is verified. The scope
                            # warning applies to the other files in each summary.
                            card["title"] = "文件元数据已变，引用前核对各旧记录的其他文件范围"
                            card.pop("recheck", None)
                            card["files"] = [{k: v for k, v in card["files"][0].items() if k != "version_changed"}]
                        note = "[工作历史] " + encode(card)
                        prefix_cost = len(work_header) + 1 if not work_delivered else 0
                        cost = len(note) + 1 + prefix_cost
                        if progress_card is not None and cost > work_budget - work_used:
                            continue  # A pathless progress card cannot convey the observation.
                        join = join_recheck(recheck_key, work_item, card, work_delivered, lines, work_budget - work_used)
                        passive_gap = (work_item.get("_summary_gap") == "passive" and recheck_key is not None
                                       and recheck_key[0] == "identity_missing")
                        if passive_gap and (notices.summary_gap_shown() or (summary_gap_included and not join)):
                            continue
                        if join:
                            position, note, cost, members = join
                        if cost > work_budget - work_used and "source_coverage" in card and not preserve_coverage:
                            # This optional label cannot displace a previously
                            # fitting file path, source warning or read contract.
                            card.pop("source_coverage")
                            note = "[工作历史] " + encode(card)
                            cost = len(note) + 1 + prefix_cost
                        if expanded:
                            if dedup.repeated(dedup.prepare("work", work_item, card)):
                                continue  # Do not downgrade an already-covered whole conclusion to an index.
                            if "files" in card:
                                without_files = {key: value for key, value in card.items() if key != "files"}
                                if dedup.repeated(dedup.prepare("work", work_item, without_files)):
                                    continue  # Extra room for unchanged files is not new conclusion content.
                        if cost > work_budget - work_used and file_notice(work_item):
                            # A complete file path carries the actionable fact.
                            # Related source IDs are optional; do not ack IDs
                            # removed to keep that fact inside the shared pool.
                            members = work_item.get("_notice_members", [work_item])
                            while card.get("related_memories") and cost > work_budget - work_used:
                                card["related_memories"].pop()
                                members = members[:-1]
                                if not card["related_memories"]:
                                    card.pop("related_memories")
                                paths = {path for member in members for path in member["_changed_file_paths"]}
                                work_item = dict(work_item, _notice_members=members, _changed_file_paths=sorted(paths))
                                card["files"] = [file for file in card["files"]
                                                 if file_state_key(file, work_item["file_state"]) in paths]
                                note = "[工作历史] " + encode(card)
                                cost = len(note) + 1 + prefix_cost
                            while len(card.get("files", [])) > 1 and cost > work_budget - work_used:
                                card["files"].pop()
                                note = "[工作历史] " + encode(card)
                                cost = len(note) + 1 + prefix_cost
                        if cost > work_budget - work_used:
                            # Prefer a whole conclusion to optional file decoration.
                            card.pop("files", None)
                            index_title = (compact_title(work_item, 40) if stage_title and card["title"] == heading
                                           else clip(card["title"], 40))
                            if not expanded:
                                card.pop("summary", None)
                                if request_label:
                                    # Preserve the topic and trailing qualifier from
                                    # the original title, without clipping twice.
                                    title = work_item["title"]
                                    card.update(title=title if len(title) <= 40 else title[:23] + "…" + title[-16:],
                                                read_required=True)
                                else:
                                    card["title"] = index_title
                            note = "[工作历史] " + encode(card)
                            cost = len(note) + 1 + prefix_cost
                            if expanded and dedup.repeated(dedup.prepare("work", work_item, card)):
                                continue
                        if expanded and cost > work_budget - work_used:
                            # A conclusion and its conditions stay indivisible.
                            # Keep an index if they cannot fit; never slice to 80.
                            card.pop("summary", None)
                            card["title"] = index_title
                            note = "[工作历史] " + encode(card)
                            cost = len(note) + 1 + prefix_cost
                        if self.host == "antigravity" and delivery == "ephemeral":
                            compact_warning = notices.compact_ephemeral_unverified_warning(work_item, card)
                            if compact_warning is not card:
                                card = compact_warning
                                note = "[工作历史] " + encode(card)
                                cost = len(note) + 1 + prefix_cost
                        if cost > work_budget - work_used:
                            continue
                        # A new edit may replace only an otherwise fitting, repeated
                        # secondary index. Keep summaries, risks and the best match.
                        if (progress_option and len(work_delivered) == 1 and not current_solutions
                                and not (join or changed_work or source_risk or handoff or file_recheck
                                         or expanded or card.get("summary") or card.get("files"))
                                and work_delivered[0]["memory_id"] == work_items[0]["memory_id"]
                                and work_item["memory_id"] == work_items[1]["memory_id"]):
                            from .compact_progress import recovery_index
                            option = recovery_index(self, project, conversation, current_task, progress_option,
                                                    workspace, effective, notices)
                            if option and not suppress_work(self, project, option[0], [*delivered, *candidate_delivered]):
                                preview = "[工作历史] " + encode(option[1])
                                if len(preview) + 1 <= work_budget - work_used:
                                    work_item, card = option
                                    note, cost = preview, len(preview) + 1
                        delivery_entry = dedup.prepare("work", work_item, card)
                        if dedup.repeated(delivery_entry):
                            continue
                        if notices.index_repeated(work_item, card):
                            continue
                        visible_paths = visible_file_keys(card)
                        if file_notice(work_item) and not visible_paths.intersection(
                                work_item.get("_changed_file_paths", work_item["file_state"])):
                            continue  # An omitted/clipped path cannot acknowledge a file fact.
                        update_receipt = notices.update_receipt(work_item, card)
                        if (notices.update_repeated(update_receipt) or notices.repeated_outside_warning(
                                work_item, card, update_receipt, task_state, work_context_epoch)):
                            continue
                        if not work_delivered:
                            lines.append(work_header)
                        elif not join and not (source_risk or changed_work or file_recheck or handoff):
                            join = join_reports(work_item, card, work_delivered, lines, cost)
                            if join:
                                position, note, cost, members = join
                        # Preserve pending observations for paths omitted by
                        # the shared budget, including secondary merged IDs.
                        if join:
                            lines[position] = note
                            work_delivered[position] = dict(work_delivered[position], _notice_members=members)
                        else:
                            lines.append(note)
                            work_delivered.append(dict(work_item, _visible_file_paths=visible_paths,
                                                       _recheck_identity=recheck_key if visible_paths or not files else None))
                        work_used += cost
                        if passive_gap:
                            summary_gap_included = True
                        notices.record(work_item, card)
                        notices.record_index(work_item, card)
                        notices.record_update(update_receipt)
                        if shortened_conclusion or (expanded and card.get("summary") == expanded):
                            conclusion_used = True
                        dedup.record(delivery_entry)
                    if work_delivered:
                        visible = visible_exposures(work_delivered)
                        recorded = self.work_record_exposure(
                            project, conversation, visible, agent_id=agent_id, delivery=delivery,
                            task_state=task_state, compact=compact, context_epoch=work_context_epoch, workspace=workspace,
                            method="hook", context_handle=context_handle, expected_epoch=epoch)
                        if summary_gap_included and recorded["recorded"] == len(visible):
                            notices.record_summary_gap()
                        self._metric(project, "work_indices_delivered", len(work_delivered))
                except ContractError:
                    dedup.entries = work_coverage
                    dedup.pending = work_pending
                    self.db.execute("ROLLBACK TO optional_work_context")
                    self.db.execute("RELEASE optional_work_context")
                    raise
                except (sqlite3.Error, OSError, ValueError, TypeError, KeyError):
                    dedup.entries = work_coverage
                    dedup.pending = work_pending
                    self.db.execute("ROLLBACK TO optional_work_context")
                    self.db.execute("RELEASE optional_work_context")
                    del lines[work_line_start:]
                    work_delivered = []
                    work_context_failed = True
                else:
                    self.db.execute("RELEASE optional_work_context")
            if work_context_failed:
                self._metric(project, "work_context_failed")
            if candidate_context_failed:
                self._metric(project, "candidate_context_failed")
            if candidate_delivered:
                self._metric(project, "candidate_reference_injected", len(candidate_delivered))
            # Reserve even the optional registered goal before fitting an index.
            if goal_line is not None:
                note = "[Agent Learning] 已登记任务目标 " + encode(clean(goal))
                if len(note) <= remaining():
                    lines.insert(goal_line, note)
                    formal_end += 1
            focus_ref = None
            if (supplement and not file_only and not work_context_failed and not candidate_context_failed
                    and eligible == len(delivered) < 3 and not any(pending_source_risk(i) for i in validated)):
                cost = 0 if delivered else len(header) + 1
                note = task_focus.deliver(self, project, conversation, supplement, manifest, effective,
                    active_scope, environment, workspace, dedup, [*delivered, *candidate_delivered, *work_delivered],
                    remaining() - cost)
                if note:
                    # Keep JSON with formal references, above the work-history
                    # heading, even though it gets last priority for space.
                    lines[formal_end:formal_end] = [note] if delivered else [header, note]
                    delivered.append(supplement)
                    if f"{supplement['knowledge_id']}@{supplement['revision']}" not in prior:
                        new_delivered.append(supplement)
                    focus_ref = {"knowledge_id": supplement["knowledge_id"], "revision": supplement["revision"],
                                 "match": {"task_focus": True}}
            if new_delivered:
                self._metric(project, "knowledge_injected", len(new_delivered))
            if delivered and delivery == "ephemeral":
                self._metric(project, "ephemeral_cards_delivered", len(delivered))
            if dismissed:
                if not tool_only and previous != dismissal:
                    self.db.execute(f"UPDATE {table} SET retrieval_signature=?,retrieval_refs='[]' WHERE {where}",
                                    (dismissal, *key))
            elif (should_search or resume_focus) and (not file_only or fault) and not (previous == GOAL_READY and fault):
                refs = [{"knowledge_id": i["knowledge_id"], "revision": i["revision"], "match": i.get("match", {})} for i in recalled[:10]]
                if focus_ref:
                    refs.append(focus_ref)
                saved_signature = signature
                if retryable:
                    # 最短五秒、最长一分钟；提醒链在冷却期间仍独立运行。
                    delay = search_result.get("retrieval", {}).get("retry_after_seconds", 5)
                    delay = max(5, min(60, delay if isinstance(delay, (int, float)) else 5))
                    saved_signature = f"retry:{time.time() + delay}:{signature}"
                elif reuse_across_turns and (diagnostics.get("scan_limit_reached") or diagnostics.get("unreadable_records")
                                             or search_result.get("retrieval", {}).get("scan_truncated")):
                    # 扫描未完成或记录不可读时，只在本次执行版本内复用。
                    saved_signature = "partial:" + digest([signature, self._task_key(task)])
                elif focus and delivery == "ephemeral" and not _query_available:
                    saved_signature = "await-input:" + signature
                self.db.execute(f"UPDATE {table} SET retrieval_signature=?,retrieval_refs=? WHERE {where}",
                                (replay_prefix + saved_signature, encode(refs), *key))
            if not file_only and not empty_start and (_query_available or effective.strip()):
                # Missing input without an active goal leaves the saved focus
                # intact for a later, explicitly observed continuation.
                # Preserve the identity guard on continuation/compaction. One
                # extra character preserves the unsafe boundary for huge input;
                # its truncated prefix can never silently become a safe query.
                self.db.execute(f"UPDATE {table} SET last_query=? WHERE {where}",
                                (effective[:_MAX_QUERY_CHARS + 1], *key))
            if fault:
                refs = [{"knowledge_id": i["knowledge_id"], "revision": i["revision"], "match": i.get("match", {})}
                        for i in items[:5]]
                for ref in refs:
                    ref["retrieval_signature"] = fault_result_signature
                pending = [ref for ref in refs if f"{ref['knowledge_id']}@{ref['revision']}" not in prior]
                self.db.execute("UPDATE context_faults SET state=?,results=? WHERE project=? AND conversation=? AND agent=? AND signature=?",
                                ("pending" if retryable or fault["state"] == "pending" and not should_search
                                 else "ready" if pending else "done", encode(pending), project, conversation, agent_id or "", fault["signature"]))
                if should_search:
                    self._metric(project, "failure_retrievals")
            if orphan_fault and not (retryable or cooling or (eligible and not delivered)):
                self.db.execute("UPDATE dsh_faults SET state='queried' WHERE project=? AND conversation=? AND signature=?",
                                (project, conversation, orphan_fault["signature"]))
            if _outcome is not None:
                # 原生无任务故障与上下文故障共用检索/冷却结果；没有容纳任何
                # 有效卡时保留待办，不能把生成句柄误记为已交付解决经验。
                _outcome.update(searched=should_search, cooling=cooling,
                                retryable=retryable, delivered_cards=len(delivered),
                                delivery_pending=bool(eligible and not delivered),
                                delivered_work_indices=len(work_delivered))
            output = "\n".join(lines)
        # Cache failures cannot roll back notification acknowledgements or
        # authoritative exposure bookkeeping for the complete rendered output.
        dedup.flush(output=output, work_delivered=work_delivered)
        return output
