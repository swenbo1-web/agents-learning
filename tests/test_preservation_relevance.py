"""A preserved side condition can rank a match, but cannot supply its entire subject."""
import unittest

from agent_learning import candidate_references as refs
from agent_learning.knowledge_index import _match_info, normalized_query_plan
from agent_learning.semantic_retrieval import SEMANTIC_DEFAULTS
from tests import test_automatic_action_relevance as fixtures
from tests.test_hybrid_retrieval import LocalEmbeddings


class PreservationRelevanceTests(unittest.TestCase):
    setUp = fixtures.AutomaticActionRelevanceTests.setUp
    runtime = fixtures.AutomaticActionRelevanceTests.runtime
    work = fixtures.AutomaticActionRelevanceTests.work
    publish = fixtures.AutomaticActionRelevanceTests.publish
    candidate = fixtures.AutomaticActionRelevanceTests.candidate
    automatic_ids = fixtures.AutomaticActionRelevanceTests.automatic_ids
    history_displays = fixtures.AutomaticActionRelevanceTests.history_displays

    QUERY = "修复松开方向键后右键急停延迟的问题，沿输入采样、接触和减速链路核对，保留多人碰撞。"
    TITLE = "旧版界面修复与离线验收记录"
    SIDE = "保留原有计分板，多人碰撞尚待实机验收。"
    MAIN = "右键急停延迟需先核对减速开始时的接触时刻。"

    def test_side_phrase_alone_does_not_trigger_automatic_or_cached_recovery(self):
        side, main = self.publish(self.TITLE, self.SIDE), self.publish("急停输入", self.MAIN)
        for query in (self.QUERY, "保留多人碰撞，修复右键急停延迟。", "修复右键急停，保持多人碰撞不变。"):
            with self.subTest(query=query):
                for _ in range(2):
                    items = self.r.search(self.p, query, limit=1, _automatic=True)["items"]
                    self.assertEqual([i["knowledge_id"] for i in items], [main])
                manual = self.r.search(self.p, query)["items"]
                old = next(i for i in manual if i["knowledge_id"] == side)
                self.assertIn("多人", old["match"]["matched_terms"])
                self.assertFalse(old["match"]["auto_eligible"])
                self.assertEqual(old["match"]["auto_exclusion_reason"], "preservation_only")
        self.assertIn(side, self.automatic_ids("多人碰撞"))
        self.assertIn(side, self.automatic_ids("保留多人碰撞"))
        self.assertIn(side, self.automatic_ids("修复多人碰撞异常，保留多人碰撞。"))

    def test_automatic_history_and_compaction_on_each_host(self):
        for host in ("codex", "dsh", "antigravity"):
            with self.subTest(host=host):
                r, p = (self.r, self.p) if host == "codex" else self.runtime(host)
                old, main = (self.work(text, runtime=r, project=p) for text in (self.SIDE, self.MAIN))
                for output in self.history_displays(r, p, self.QUERY):
                    self.assertNotIn(old, output)
                    self.assertIn(main, output)
                self.assertIn(old, [x["memory_id"] for x in r.work_search(p, self.QUERY)["items"]])

    def test_pending_references_do_not_spend_the_only_slot_on_a_side_condition(self):
        old = self.candidate(self.TITLE, self.SIDE)
        main = self.candidate("右键急停延迟", self.MAIN)
        refs.configure(self.r, self.p, True, 0)
        self.assertEqual([x["candidate_id"] for x in refs.search(self.r, self.p, self.QUERY, limit=1)], [main])
        self.assertNotIn(old, [x["candidate_id"] for x in refs.search(self.r, self.p, self.QUERY, limit=3)])
        self.assertTrue(refs.assess(self.r, self.p, old)["eligible"])

    def test_hybrid_ranking_cannot_bypass_missing_primary_topic(self):
        provider = LocalEmbeddings()
        self.addCleanup(provider.close)
        self.r.config["retrieval"]["semantic"] = {**SEMANTIC_DEFAULTS, "enabled": True,
            "model": "fixture", "url": provider.url}
        old = self.publish(self.TITLE, self.SIDE)
        self.r.semantic_refresh(self.p)
        self.assertNotIn(old, self.automatic_ids())
        item, = self.r.search(self.p, self.QUERY)["items"]
        self.assertEqual(item["match"]["semantic_score"], 1)
        self.assertFalse(item["match"]["auto_eligible"])

    def test_explicit_retention_as_the_goal_and_ambiguous_requests_keep_their_gate(self):
        old = self.publish(self.TITLE, self.SIDE)
        for query in ("继续优化，保留多人碰撞", "修复界面后如何保留多人碰撞？",
                      "保留多人碰撞，检查一下", "修复界面，保留多人碰撞并检查判定",
                      "修复界面，保留多人碰撞为什么失败？"):
            with self.subTest(query=query):
                self.assertIn(old, self.automatic_ids(query))

    def test_english_secondary_clause_and_concrete_issue(self):
        old = self.publish("Compatibility matrix", "Preserve legacy database connection pool configuration.")
        query = "Fix latency, preserve legacy database connection pool configuration."
        self.assertNotIn(old, self.automatic_ids(query))
        self.assertIn(old, self.automatic_ids("Preserve legacy database connection pool configuration."))
        direct = self.publish("E_TIMING", "Preserve legacy database connection pool configuration.")
        self.assertIn(direct, self.automatic_ids("Fix E_TIMING, preserve legacy database connection pool configuration."))

    def test_nouns_and_continued_actions_do_not_switch_roles(self):
        for name in ("字段映射", "并发控制", "并行渲染"):
            with self.subTest(name=name):
                old = self.publish(name, name + "离线验收记录")
                self.assertNotIn(old, self.automatic_ids("修复输入延迟，保留" + name))
        current = self.publish("Connection pool", "Keep testing the database connection pool configuration.")
        self.assertIn(current, self.automatic_ids(
            "Fix billing latency, keep testing the database connection pool configuration."))
        for query in ("修复输入延迟，保留字冲突", "修复输入延迟，保留并检查字段映射"):
            self.assertNotIn("preservation", normalized_query_plan(query)["automatic_intent"])

    def test_missing_projected_text_cannot_supply_a_preservation_rule(self):
        query = "修复发布脚本，保留原始数据。"
        plan = normalized_query_plan(query)
        weights = dict.fromkeys(plan["terms"], 1)
        for missing in ("title", "content"):
            body = {"title": "原始数据", "content": "原始数据", missing: None}
            info = _match_info(body, weights, len(weights), query, _intent=plan["automatic_intent"])
            self.assertEqual(info.get("auto_exclusion_reason"), "preservation_only")

    def test_explicit_source_preservation_guard_survives_without_the_bug_topic(self):
        guard = "保留原始数据，不要删除原件。"
        policy = self.publish("清理规则", guard)
        old = self.publish("月度汇总", "原始数据本月已归档。")
        work = self.work(guard, kind="UserPromptSubmit")
        query = "修复发布脚本，保留原始数据。"
        self.assertIn(policy, self.automatic_ids(query))
        self.assertNotIn(old, self.automatic_ids(query))
        ids = [item["memory_id"] for item in self.r.work_context_items(
            self.p, "reader", query, workspace=self.workspace)]
        self.assertIn(work, ids)

    def test_long_secondary_clause_cannot_dilute_a_clear_primary_match(self):
        main = self.publish("Queue failure", "Repair the queue latency on restart.")
        background = self.publish("Database connection pool configuration", "Repair the queue on restart.")
        subject = "Repair the queue latency"
        query = subject + ", preserve database connection pool configuration."
        self.assertIn(main, self.automatic_ids(subject))
        self.assertEqual(self.r.search(self.p, query, limit=1, _automatic=True)["items"][0]["knowledge_id"], main)
        self.assertIn(background, [x["knowledge_id"] for x in self.r.search(self.p, query)["items"]])
        self.assertNotIn(main, self.automatic_ids(query.replace("latency", "E_TIMING")))


if __name__ == "__main__":
    unittest.main()
