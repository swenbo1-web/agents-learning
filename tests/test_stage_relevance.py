"""Shared project scope is not a new task's subject, even after compaction."""
import json
import unittest
from unittest.mock import patch

from agent_learning.antigravity import AntigravityAdapter
from agent_learning.automatic_relevance import has_constraint, report_expiry, stage_background, stage_focus
from agent_learning.semantic_retrieval import SEMANTIC_DEFAULTS
from tests import test_automatic_action_relevance as fixtures
from tests.test_hybrid_retrieval import LocalEmbeddings


class StageRelevanceTests(unittest.TestCase):
    setUp = fixtures.AutomaticActionRelevanceTests.setUp
    runtime = fixtures.AutomaticActionRelevanceTests.runtime
    candidate = fixtures.AutomaticActionRelevanceTests.candidate
    automatic_ids = fixtures.AutomaticActionRelevanceTests.automatic_ids
    history_displays = fixtures.AutomaticActionRelevanceTests.history_displays

    QUERY = "精密装配引擎第七阶段，校准轨迹偏移和连续姿态的局部误差"
    TALLY = "共提交 40 次请求，39 份答复完整，缺失答复保留在分母中。"

    def fact(self, title, content, *, kind="fact"):
        candidate = self.candidate(title, content, applicability="精密装配引擎的独立验收。",
                                   knowledge_kind=kind)
        return self.r.publish(self.p, candidate)["knowledge_id"]

    def older(self):
        return {self.fact("第二阶段标注报告", "测试通过，测量样品换批。"),
                self.fact("第3阶段采样报告", "已经完成，追问记录留存。"),
                self.fact("第四阶段采集结果", "已交付，采用校准附件。")}

    def test_scope_only_facts_do_not_fill_restore_slots_on_any_host(self):
        for host in ("codex", "dsh", "antigravity"):
            with self.subTest(host=host):
                if host != "codex":
                    self.r, self.p = self.runtime(host)
                weak = self.older()
                useful = self.fact("第五阶段校准报告", "轨迹偏移的温度影响需要单独测量。")
                current = self.fact("第七阶段校验报告", "连续姿态的插值错误已经修正。")
                for output in self.history_displays(self.r, self.p, self.QUERY):
                    self.assertIn(current, output)
                    self.assertIn(useful, output)
                    self.assertFalse(any(old in output for old in weak))
                self.assertEqual(set(self.automatic_ids()), {current, useful})
                manual = self.r.search(self.p, self.QUERY, limit=10)["items"]
                self.assertEqual({i["knowledge_id"] for i in manual}, weak | {current, useful})

    def test_weak_fallback_is_single_and_stable_until_a_better_match_is_published(self):
        weak = self.older()
        ids = self.automatic_ids()
        self.assertEqual(len(ids), 1)
        self.assertIn(ids[0], weak)
        self.assertEqual(self.automatic_ids(), ids)
        useful = self.fact("第六阶段标定报告", "局部误差比原计划低。")
        self.assertEqual(self.automatic_ids(), [useful])
        self.assertEqual(self.automatic_ids(), [useful])

    def test_denominator_observation_does_not_compete_with_a_real_constraint_on_any_host(self):
        for host in ("codex", "dsh", "antigravity"):
            with self.subTest(host=host):
                if host != "codex":
                    self.r, self.p = self.runtime(host)
                old = self.fact("第五阶段盲测结果", self.TALLY)
                rule = self.fact("第三阶段采样报告", "复核时必须将缺失答复保留在分母中。")
                current = self.fact("第七阶段校准记录", "连续姿态的局部误差已降至目标范围。")
                for output in self.history_displays(self.r, self.p, self.QUERY):
                    self.assertNotIn(old, output)
                    self.assertIn(rule, output)
                    self.assertIn(current, output)
                manual = self.r.search(self.p, self.QUERY, limit=10)["items"]
                self.assertEqual({i["knowledge_id"] for i in manual}, {old, rule, current})
                self.assertIn(old, self.automatic_ids("精密装配引擎第七阶段，核对缺失答复的统计口径"))

    def test_lone_tally_falls_back_to_an_index(self):
        old = self.fact("第五阶段盲测结果", self.TALLY)
        for output in self.history_displays(self.r, self.p, self.QUERY):
            card = json.loads(next(line for line in output.splitlines() if old in line))
            self.assertEqual(card["reference_status"], "historical_scope")
            self.assertTrue(card["read_required"])
            self.assertFalse(card.get("content_summary"))

    def test_previous_ranking_cache_cannot_displace_a_constraint(self):
        old = self.fact("精密装配引擎第五阶段盲测结果", self.TALLY)
        rule = self.fact("第三阶段采样报告", "复核时必须将缺失答复保留在分母中。")

        def top_hit():
            item, = self.r.search(self.p, self.QUERY, limit=1, _automatic=True)["items"]
            return item["knowledge_id"]

        with (patch("agent_learning.knowledge_index._RANK_POLICY_VERSION", 8),
              patch("agent_learning.knowledge_index.stage_background", return_value=False)):
            self.assertEqual(top_hit(), old)
        self.assertEqual(top_hit(), rule)
        self.assertEqual(top_hit(), rule)

    def test_changed_objective_replaces_previously_displayed_stage(self):
        for host in ("codex", "dsh", "antigravity"):
            with self.subTest(host=host):
                if host != "codex":
                    self.r, self.p = self.runtime(host)
                weak = self.older()
                useful = self.fact("第五阶段校准报告", "轨迹偏移的温度影响需要单独测量。")
                current = self.fact("第七阶段校验报告", "连续姿态的插值错误已经修正。")
                outputs = self.history_displays(self.r, self.p, "精密装配引擎第四阶段，记录测量样品和校准附件。")
                before = next(outputs)
                self.assertTrue(any(old in before for old in weak))
                chat = self.r.host_conversation("reader")
                task = self.r.task(self.p, chat)
                self.r.task_update(self.p, chat, self.QUERY, expected_task_id=task["id"],
                                   expected_revision=task["revision"], expected_write_version=task["write_version"])
                if host == "antigravity":
                    # A new native input, not a synthetic compaction event.
                    result = AntigravityAdapter(self.r, self.workspace).handle("PreInvocation", {
                        "workspacePaths": [str(self.workspace)], "conversationId": "reader",
                        "initialNumSteps": 4, "invocationNum": 2, "lastUserInput": self.QUERY})
                    after = "\n".join(step.get("ephemeralMessage", "") for step in result["injectSteps"])
                else:
                    after = next(outputs)
                self.assertFalse(any(old in after for old in weak))
                self.assertIn(useful, after)
                self.assertIn(current, after)

    def test_fallback_is_a_single_index_not_a_repeated_claim(self):
        for host in ("codex", "dsh", "antigravity"):
            with self.subTest(host=host):
                if host != "codex":
                    self.r, self.p = self.runtime(host)
                self.older()
                single, = self.automatic_ids()
                for output in self.history_displays(self.r, self.p, self.QUERY):
                    self.assertEqual(output.count("knowledge_id"), 1)
                    self.assertIn(single, output)
                    card = json.loads(next(line for line in output.splitlines() if single in line))
                    self.assertEqual(card["reference_status"], "historical_scope")
                    self.assertTrue(card["read_required"])
                    self.assertFalse(card.get("content_summary"))

    def test_hybrid_cold_and_cached_recall_keep_the_direct_match(self):
        provider = LocalEmbeddings()
        self.addCleanup(provider.close)
        self.r.config["retrieval"]["semantic"] = {**SEMANTIC_DEFAULTS, "enabled": True,
            "model": "fixture", "url": provider.url}
        old = self.fact("Phase 2 report", "Samples from the prior batch were unloaded.")
        useful = self.fact("Stage 3 results", "Compared mesh compression with the baseline.")
        query = "Phase 7. Verify mesh interpolation."
        self.r.semantic_refresh(self.p)
        for _ in range(2):
            item, = self.r.search(self.p, query, _automatic=True)["items"]
            self.assertEqual(item["knowledge_id"], useful)
            self.assertEqual(item["match"]["method"], "hybrid")
        manual = self.r.search(self.p, query)["items"]
        self.assertEqual({i["knowledge_id"] for i in manual}, {old, useful})

    def test_concrete_identity_and_evidence_guards(self):
        focus = stage_focus("第十一阶段，核对样本位置和抓取角度")
        fact = dict(knowledge_kind="fact", category="project", validation_level="reported",
                    title="第十阶段交付记录", content="已完成采样。")
        self.assertTrue(stage_background(focus, fact, fact))
        for change in (dict(validation_level="tool_success"), dict(category="environment"),
                       dict(title="第十一阶段交付记录"), dict(title="第十二阶段报告"),
                       dict(title="第1阶段与第3阶段报告"), dict(title="版本 2.0 对照报告"),
                       dict(content="第十一阶段的起始数据来自本次采样。")):
            with self.subTest(change=change):
                body = dict(fact, **change)
                self.assertFalse(stage_background(focus, body, body))
        self.assertIsNone(stage_focus("Stage 7.2 mesh interpolation"))
        self.assertIsNone(stage_focus("Compare Phase 7 mesh transforms"))
        for stage in (2, 3):
            self.fact(f"第{stage}阶段配置报告", "E_BAD_OFFSET 出现在启动时。")
        self.assertEqual(len(self.automatic_ids(self.QUERY + "，排查 E_BAD_OFFSET")), 2)

    def test_guards_methods_and_actions_keep_independent_relevance(self):
        rule = self.fact("第三阶段采集规则", "必须记录采集温度。")
        method = self.fact("第二阶段采样报告", "正确做法是先转换坐标。")
        solution = self.fact("第四阶段修复记录", "已完成按钮间距修复。", kind="solution")
        self.assertEqual(set(self.automatic_ids()), {rule, method, solution})

    def test_statistical_retention_is_local_to_stage_relevance(self):
        focus = stage_focus(self.QUERY)
        fact = dict(knowledge_kind="fact", category="project", validation_level="reported",
                    title="第五阶段测试结果", content="测试通过。" + self.TALLY)
        self.assertTrue(has_constraint(fact["content"]))
        self.assertIsNotNone(report_expiry(dict(fact, content="测试通过。"), 123))
        self.assertIsNone(report_expiry(fact, 123))
        for change in (dict(content="缺失答复保留在分母中。"),
                       dict(title="第五阶段采样", content="样本总数 50，2 个失败样本仍保留在统计分母内。"),
                       dict(title="第五阶段采样", content="已返回 18/20；超时的请求均保留在分母中。")):
            with self.subTest(change=change):
                body = dict(fact, **change)
                self.assertTrue(stage_background(focus, body, body))
        for change in (dict(title="第五阶段统计规则"), dict(knowledge_kind="solution"),
                       dict(title="第五阶段统计要求"),
                       dict(title="第五阶段采样", content="缺失答复保留在分母中。"),
                       dict(content=self.TALLY + "保留全部原始数据。"),
                       dict(content=self.TALLY + "正确做法是复核轨迹。"),
                       dict(content="下轮统计，缺失答复保留在分母中。"),
                       dict(content="请注意，缺失答复保留在分母中。"),
                       dict(content="默认，缺失答复保留在分母中。"),
                       dict(content="本次测试 40 次。建议下次测量时，缺失答复保留在分母中。"),
                       dict(content="缺失答复应保留在分母中。"),
                       dict(content="后续将缺失答复保留在分母中。"),
                       dict(content="请把超时的请求保留在分母中。"),
                       dict(content="失败样本保留在归档目录中。"),
                       dict(content="Keep missing responses in the denominator."),
                       dict(content=self.TALLY + "连续姿态的轨迹偏移也受影响。")):
            with self.subTest(change=change):
                body = dict(fact, **change)
                self.assertFalse(stage_background(focus, body, body))

    def test_comparisons_and_ambiguous_goals_keep_all_matches(self):
        weak = self.older()
        for query in ("精密装配引擎第七阶段", "精密装配引擎第七阶段，回顾历史测量记录",
                      "精密装配引擎第七阶段与第二阶段测量比较", "精密装配引擎的测量范围"):
            with self.subTest(query=query):
                self.assertEqual(set(self.automatic_ids(query)), weak)
