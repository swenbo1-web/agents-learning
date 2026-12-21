"""Automatic recall for a narrow positive goal with a separate no-edit boundary."""
import json
import sqlite3
import time
import unittest
from unittest.mock import patch

from agent_learning import knowledge_index
from tests import test_stage_relevance as fixtures


class TaskFocusTests(unittest.TestCase):
    setUp = fixtures.StageRelevanceTests.setUp
    runtime = fixtures.StageRelevanceTests.runtime
    candidate = fixtures.StageRelevanceTests.candidate
    fact = fixtures.StageRelevanceTests.fact
    history_displays = fixtures.StageRelevanceTests.history_displays

    QUERY = "优化 K2 的管线调度，缩短队列等待时间。不改 K7、主线和默认配置。"

    def main(self):
        return self.fact("K2 管线调度与队列等待时间基准", "K2 的管线调度采用分段合并，缩短队列等待时间。")

    def joint(self, padding=0):
        extra = "".join(f"独立样本编号{i}，试验记录包括采集环境与调度时序。" for i in range(32))[:padding]
        guard = self.fact("K2 和 K7 双端约束", "K2 与 K7 的管线调度必须保持报文顺序一致。" + extra)
        past = self.fact("K2 和 K7 联调回顾", "K2 和 K7 曾共同测量管线调度效率。" + extra)
        return guard, past

    @staticmethod
    def cards(output):
        return {item["knowledge_id"]: item for line in output.split("\n") if line.startswith("{")
                and "knowledge_id" in (item := json.loads(line))}

    def context(self, goal=None, *, session="reader", scope=None, **kwargs):
        query = goal or self.QUERY
        conversation = self.r.host_conversation(session)
        self.r.task_update(self.p, conversation, query, scope=scope)
        return self.r._context(self.p, conversation, query, workspace=self.workspace, **kwargs)

    def test_strict_results_unchanged_with_one_spare_index_on_all_hosts(self):
        for host in ("codex", "dsh", "antigravity"):
            with self.subTest(host=host):
                if host != "codex":
                    self.r, self.p = self.runtime(host)
                guard, past = self.joint()
                focus = self.main()
                self.fact("K7 管线调度与队列等待时间基准", "K7 的管线调度需要预热。")
                self.fact("K2 管线调度的备用路径", "缩短队列等待时间需要修改另一端的接收程序。")
                before = self.r.search(self.p, self.QUERY)
                strict = self.r.search(self.p, self.QUERY, _automatic=True)
                self.assertEqual({i["knowledge_id"] for i in strict["items"]}, {guard, past})
                with patch.object(self.r, "_semantic_prepare", wraps=self.r._semantic_prepare) as prepare:
                    results = list(self.history_displays(self.r, self.p, self.QUERY))
                self.assertEqual(prepare.call_count, 1 if host == "antigravity" else 3)
                for output in results:
                    cards = self.cards(output)
                    self.assertEqual(set(cards), {guard, past, focus})
                    self.assertIn("保持报文顺序", cards[guard]["content_summary"])
                    self.assertEqual(cards[focus]["reference_role"], "task_focus")
                    self.assertTrue(cards[focus]["read_required"])
                    self.assertNotIn("content_summary", cards[focus])
                    self.assertNotIn("分段合并", output)
                    self.assertNotIn("修改另一端", output)
                    self.assertEqual(cards[focus]["validation_level"], "reported")
                    self.assertLessEqual(len(output), self.r.config["injection_max_chars"])
                self.assertEqual(before["items"], self.r.search(self.p, self.QUERY)["items"])
                self.assertEqual(strict["items"], self.r.search(self.p, self.QUERY, _automatic=True)["items"])

    def test_short_prompt_then_registered_goal_keeps_handoff_at_every_budget(self):
        for padding in (0, 150, 200, 250, 300, 360, 430):
            with self.subTest(padding=padding):
                self.serial += 1
                self.r, self.p = self.runtime()
                guard, past = self.joint(padding)
                focus = self.main()
                def hook(event, turn, **kwargs):
                    result = self.r.handle_hook(dict(hook_event_name=event, session_id="reader",
                        cwd=str(self.workspace), turn_id=str(turn), **kwargs))
                    return result["hookSpecificOutput"]["additionalContext"]

                first = hook("UserPromptSubmit", 1, prompt="继续推进 K2 模块开发")
                self.assertNotIn(focus, first)
                conv = self.r.host_conversation("reader")
                task = self.r.task_update(self.p, conv, self.QUERY)
                with self.r.transaction():
                    event, _ = self.r._event(self.p, conv, "Stop", {
                        "last_assistant_message": "K2 的管线调度已测单机吞吐，双端尚未复测。下轮测尾部延迟。"},
                        task_id=task["id"], task_revision=task["revision"], outcome="reported")
                    handoff = self.r._work_capture_event(self.p, event["id"], self.workspace)
                output = hook("SessionStart", 2, source="compact")
                self.assertIn(handoff["memory_id"], output)
                self.assertIn("task_handoff", output)
                self.assertIn(guard, output)
                self.assertIn(past, output)
                self.assertLessEqual(len(output), self.r.config["injection_max_chars"])
                if not padding:
                    self.assertIn(focus, output)
                if padding >= 360:
                    self.assertNotIn(focus, output)
                    self.assertFalse(self.r.db.execute("SELECT 1 FROM context_exposures WHERE project=? "
                        "AND conversation=? AND knowledge_id=?", (self.p, conv, focus)).fetchone())

    def test_only_one_topic_bound_lookup_in_noise_and_no_drip_on_repeat(self):
        focus = self.main()
        self.fact("K2 管线调度记录", "K2 的管线调度可复测。")
        for n in range(12):
            self.fact(f"K2 新配色 {n}", "管线调度。" * 3 + str(n))
        with patch.object(knowledge_index, "lexical_rows", wraps=knowledge_index.lexical_rows) as fts:
            first = self.context()
            second = self.r._context(self.p, self.r.host_conversation("reader"), self.QUERY, workspace=self.workspace)
        self.assertEqual(list(self.cards(first)), [focus])
        self.assertFalse(self.cards(second))
        self.assertEqual(fts.call_count, 2)
        self.assertEqual(fts.call_args.kwargs["max_candidates"], 8)

    def test_title_covering_both_the_subject_and_requested_metric_wins_over_repeated_prose(self):
        focus = self.main()
        self.fact("K2 管线调度的备用路径", "优化 K2 的管线调度，缩短队列等待时间，需要改动另一端。")
        self.assertEqual(list(self.cards(self.context())), [focus])

    def test_ephemeral_missing_input_neither_repeats_retrieval_nor_exposes_the_index(self):
        for start in (True, False):
            with self.subTest(initial_input=start):
                self.serial += 1
                self.r, self.p = self.runtime("antigravity")
                guard, past = self.joint()
                focus = self.main()
                conv = self.r.host_conversation(f"reader-{start}")
                self.r.task_update(self.p, conv, self.QUERY)
                with patch.object(self.r, "_semantic_prepare", wraps=self.r._semantic_prepare) as prepare, \
                        patch.object(knowledge_index, "lexical_rows", wraps=knowledge_index.lexical_rows) as fts:
                    seen_input = False
                    for available in (start, False, True, False, True):
                        seen_input |= available
                        output = self.r._context(self.p, conv, self.QUERY if available else "",
                            workspace=self.workspace, delivery="ephemeral", _query_available=available)
                        cards = self.cards(output)
                        self.assertEqual(set(cards), {guard, past, focus} if available else {guard, past})
                        if available:
                            self.assertTrue(cards[focus]["read_required"])
                            self.assertNotIn("content_summary", cards[focus])
                        self.assertEqual(fts.call_count, 2 if seen_input else 1)
                    self.assertEqual(prepare.call_count, 1)

    def test_no_authority_from_a_boundary_or_generic_action(self):
        focus = self.main()
        for n, query in enumerate((
            "优化 K2 和 K7 的管线调度。", "只读比较 K2 和 K7 的管线调度，不改 K7。",
            "优化 K2 的管线调度，验证 K7 兼容性，不改 K7。", "为什么 K2 的管线调度不能修改 K7？",
            "优化 K2 的管线调度。不改 K7 不行。", "优化 K2 的管线调度。除非失败，否则不改 K7。",
            "优化 K2 的管线调度。旧笔记写的是“不改 K7”。", "优化 K2 的管线调度，不改 K7.py。",
            "优化 K2 的管线调度，E_DB_LOCK 报错，不改 K7。", "优化 K2 的管线调度，不改 K7 和 K9。",
            "优化 K2 的管线调度，先验证双端兼容性。不改 K7。", "改进 K2 的代码，做好测试。不改 K7。",
            "优化 K2 的管线调度。" + "补充条件。" * 1700 + "不改 K7。"
        )):
            with self.subTest(n=n):
                self.assertNotIn(focus, self.context(query, session=f"r{n}"))

    def test_ephemeral_cached_title_rechecks_test_report_expiry(self):
        from agent_learning.automatic_relevance import BACKGROUND_SUMMARY_AGE
        self.r, self.p = self.runtime("antigravity")
        report = self.fact("K2 管线调度测试结果", "K2 管线调度已通过 12 项测试，12 项测试通过。")
        self.assertIn(report, self.context(delivery="ephemeral"))
        with patch.object(time, "time", return_value=time.time() + BACKGROUND_SUMMARY_AGE + 1):
            output = self.r._context(self.p, self.r.host_conversation("reader"), self.QUERY,
                                     workspace=self.workspace, delivery="ephemeral")
        self.assertNotIn(report, output)

    def test_goal_only_and_explicit_filters(self):
        focus = self.main()
        self.assertNotIn(focus, self.r._context(self.p, self.r.host_conversation("free"), self.QUERY))
        self.assertNotIn(focus, self.context(scope={"knowledge_filters": {"tool": "compiler"}}))
        self.assertNotIn(focus, self.context(scope={"knowledge_filters": {"knowledge_kind": "solution"}},
                                             session="restricted"))
        self.assertNotIn(focus, self.r._context(self.p, self.r.host_conversation("reader"), "", _query_available=False))
        direct = self.fact("K2 管线调度与 K7 交接约定", "优化 K2 的管线调度时必须核对 K7。")
        output = self.context(session="covered")
        self.assertIn(direct, output)
        self.assertNotIn(focus, output)

    def test_bounded_objectives_and_untrusted_boundaries(self):
        from agent_learning.task_focus import task_focus

        for text in (
            self.QUERY, "改进R3的测量时序。禁止修改R8。", "Optimize K2 queue scheduling. Do not modify K7.",
            "从 K2 之前的记录继续推进，改进管线调度与等待时间。独立验证。不改 K7、主线、正式环境，不公开内部报告。"
        ):
            with self.subTest(text=text):
                self.assertIsNotNone(task_focus(text, knowledge_index.normalized_query_plan(text)))
        for text in (
            "不改 K7。", "优化 K2 版本，不改 K7。", "优化 K2 的管线调度，不改 K7，除非验收失败。",
            "优化 K2 的管线调度，不改 K7，但要验证 K7。", "优化 K2 的管线调度到 K7 的对接，不改 K7。",
            "优化 K2 的管线调度，不改 K7.py。", "优化 K2 的管线调度。不改 K7 不行。",
            "优化 K2 的管线调度，不改 D7。", "优化 K2 的管线调度。不改 K7 的要求已取消。",
            "优化 K2 兼容性和管线调度。不改 K7。", "优化 K2 的管线调度，不改 K7？",
            "优化 K2 的管线调度，问题是为什么不改 K7。", "优化 K2 的管线调度，第七阶段。不改 K7。",
            "优化 V2 的管线调度，不改 V7。", "优化 E2 的管线调度，不改 E7。",
            "优化 K2 在 service.py 的管线调度。不改 K7。", "优化 K2 的ConfigPath设置，不改 K7。",
            "Optimize K2 queue scheduling. Do not modify K7 unless necessary.",
            "Optimize K2 queue scheduling. Log: do not modify K7.",
            "优化 K2 的管线调度。" + "背景" * 300 + "不改 K7。"
        ):
            with self.subTest(text=text[:60]):
                self.assertIsNone(task_focus(text, knowledge_index.normalized_query_plan(text)))

    def test_english_and_long_goals_need_a_positive_phrase_in_a_fact(self):
        english = self.fact("K2 queue scheduling measurements", "K2 queue scheduling needs a fixed clock.")
        other = self.main()
        self.assertIn(english, self.context("Optimize K2 queue scheduling. Do not modify K7."))
        goal = "从 K2 之前的记录继续推进，改进管线调度与等待时间。独立验证。不改 K7、主线、正式环境，不公开内部报告。"
        self.assertIn(other, self.context(goal, session="other"))
        self.assertNotIn(other, self.context("优化 K2 的色彩偏差，不改 K7。", session="paint"))

    def test_no_match_from_restrictions_or_identifiers_alone(self):
        self.fact("K2 图标记录", "图标使用深色。\n限制：不适用于管线调度。")
        self.fact("K2 图标测试", "管线测试通过，线调试完毕，调度由其他模块完成。")
        self.fact("K2 管线调度手册", "使用旧初始化步骤。", kind="solution")
        self.fact("K20 管线调度试验", "K2 也可以进行管线调度。")
        self.assertFalse(self.cards(self.context()))

    def test_index_title_must_explain_the_main_objective_without_directions(self):
        query = "优化 K2 的管线调度，限制在独立工作区。不改 K7。"
        for title, text in (
            ("K2 管线调度应该先关闭校验", "调度记录。"),
            ("K2 管线调度操作步骤", "需要同步另一端。"),
            ("K2 管线调度试验", "不适用于管线调度。"),
            ("K2 管线调度试验", "本地对比。\n限制：本条只适用于 K7。"),
            ("K2 水位测量", "在独立工作区记录过管线调度。"),
            ("K2 独立工作区水位测量", "在独立工作区采集水位。"),
        ):
            with self.subTest(title=title, text=text):
                self.serial += 1
                self.r, self.p = self.runtime()
                identity = self.fact(title, text)
                self.assertNotIn(identity, self.context(query))
        old = self.fact("K2 上轮实验的水位测量", "上轮实验只采集水位。")
        self.assertNotIn(old, self.context("从 K2 上轮实验继续推进，改进管线调度。不改 K7。", session="other"))

    def test_revocation_between_probe_and_delivery_drops_only_the_index(self):
        from agent_learning import task_focus
        guard, past = self.joint()
        focus = self.main()
        real = task_focus.propose

        def revoke(*args, **kw):
            result = real(*args, **kw)
            self.assertEqual(result["knowledge_id"], focus)
            self.assertFalse(self.r.db.in_transaction)
            self.r.revoke(self.p, focus, expected_revision=1)
            return result

        with patch.object(task_focus, "propose", revoke):
            self.assertEqual(set(self.cards(self.context())), {guard, past})
        self.assertFalse(self.r.db.execute("SELECT 1 FROM context_exposures WHERE knowledge_id=?", (focus,)).fetchone())

    def test_disputed_fact_and_stale_file_are_omitted(self):
        focus = self.main()
        with patch("agent_learning.task_focus.knowledge_file_observation", return_value={"changed": True}):
            self.assertNotIn(focus, self.context(session="stale"))
        with patch("agent_learning.task_focus.knowledge_file_observation", return_value={"unverified": True}):
            self.assertNotIn(focus, self.context(session="unknown"))
        self.r.task_update(self.p, "review", "核对独立复测")
        self.r.feedback(self.p, "review", "实测不适用", knowledge_id=focus, knowledge_revision=1)
        self.assertGreater(self.r.read(self.p, focus)["pending_counterexample_count"], 0)
        self.assertNotIn(focus, self.context(session="disputed"))

    def test_probe_and_partial_receipt_failure_leave_strict_result_and_no_false_exposure(self):
        guard, past = self.joint()
        focus = self.main()
        with patch("agent_learning.task_focus.propose", side_effect=sqlite3.OperationalError("database is locked")):
            self.assertEqual(set(self.cards(self.context())), {guard, past})
        real = self.r._record_exposure
        failed = []

        def fail_after_write(p, c, agent, items, **kw):
            real(p, c, agent, items, **kw)
            if any(item["knowledge_id"] == focus for item in items):
                failed.append(True)
                raise sqlite3.OperationalError("database is locked")

        with patch.object(self.r, "_record_exposure", fail_after_write):
            self.assertEqual(set(self.cards(self.context(session="receipt"))), {guard, past})
        self.assertEqual(failed, [True])
        self.assertFalse(self.r.db.execute("SELECT 1 FROM context_exposures WHERE knowledge_id=?", (focus,)).fetchone())
        self.assertFalse(self.r.db.execute("SELECT 1 FROM context_delivery_cache WHERE item_id=?", (focus,)).fetchone())
        row = self.r.db.execute("SELECT injected, retrieval_refs FROM contexts WHERE conversation='receipt'").fetchone()
        self.assertNotIn(focus, "".join(row))

    def test_task_boundary_and_main_subject_change(self):
        focus = self.main()
        self.r.task_update(self.p, "reader", self.QUERY)
        self.assertNotIn(focus, self.r._context(self.p, "reader", _query_available=False))
        self.assertNotIn(focus, self.r._context(self.p, "reader", "优化 K2 的色彩偏差，不改 K7。"))
        self.assertNotIn(focus, self.r._context(self.p, "reader", compact=True))
        self.assertIn(focus, self.r._context(self.p, "reader", self.QUERY))
        # Prior title-only coverage cannot suppress a later exact summary.
        later = self.r._context(self.p, "reader", "K2 管线调度与队列等待时间基准")
        self.assertIn("分段合并", self.cards(later)[focus]["content_summary"])

    def test_hidden_dependency_keeps_both_guard_and_title_without_operational_text(self):
        from agent_learning.context_observations import describe
        guard = self.fact("K2 和 K7 联调条件", "K2 与 K7 的握手顺序必须与既定约定一致。")
        index = self.fact("K2 握手顺序测量", "K2 握手顺序实验要求另一端同步变更消息格式。")
        self.fact("K2 握手顺序必须立即切换", "K2 握手顺序切换要求另一端升级。")
        output = self.context("优化 K2 的握手顺序。不改 K7。")
        self.assertEqual(set(self.cards(output)), {guard, index})
        self.assertNotIn("另一端", output)
        observed = [c for c in describe(output)["cards"] if c.get("reference_role") == "task_focus"]
        self.assertEqual([c["item_id"] for c in observed], [index])
        self.assertTrue(observed[0]["read_required"])
        self.assertNotIn("握手顺序", json.dumps(observed, ensure_ascii=False))

    def test_existing_capacity_and_fault_retrieval_take_precedence(self):
        from agent_learning import task_focus
        self.joint()
        self.fact("K2 和 K7 灰度约定", "K2 与 K7 的管线调度必须保留灰度环境。")
        focus = self.main()
        with patch.object(knowledge_index, "lexical_rows", wraps=knowledge_index.lexical_rows) as fts:
            output = self.context()
        self.assertEqual(len(self.cards(output)), 3)
        self.assertNotIn(focus, output)
        self.assertEqual(fts.call_count, 1)
        c = self.r.host_conversation("reader")
        task = self.r.task(self.p, c)
        with self.r.transaction():
            raw = dict(tool_name="compiler", tool_input={}, tool_response={"error": "E_PIPELINE"})
            event, _ = self.r._event(self.p, c, "PostToolUse", raw, task_id=task["id"],
                                     task_revision=task["revision"], outcome="failed")
            self.r._queue_fault(self.p, c, None, task, self.r.session_epoch(), raw, source_event_id=event["id"])
        self.assertIsNotNone(self.r.db.execute("SELECT 1 FROM context_faults WHERE conversation=?", (c,)).fetchone())
        with patch.object(task_focus, "propose", side_effect=AssertionError("must not probe on a fault")):
            self.assertNotIn(focus, self.r._context(self.p, c, query="继续", workspace=self.workspace))
