"""Automatic delivery must respect subjects even when fault titles overlap."""
import unittest

from tests import test_context_dedup as fixtures


class NamedSolutionScopeTests(unittest.TestCase):
    setUp = fixtures.ContextDedupTests.setUp
    source = fixtures.ContextDedupTests.source
    CONTENT = "example"

    def publish(self, name, topic="交易表列数异常", scope="第二版", level="tool_success"):
        title = f"{name} {topic}"
        source = self.source(title, capture=False, observed=level == "tool_success")
        refs = [source["event"]["id"]]
        issue = self.r.feedback(self.p, source["conversation"], title, category="operation", event_refs=refs)
        candidate = self.r.submit_candidate(self.p, problem_id=issue["id"], problem_revision=issue["revision"],
            title=title, content=f"{name} 调整解析参数并检查输出", applicability=f"{name} 交易表 {scope}",
            limitations="其他版本需核实", category="operation", validation_level=level, evidence_refs=refs)
        return self.r.publish(self.p, candidate["candidate_id"])["knowledge_id"]

    def cards(self, query, compact=False):
        text = self.r._context(self.p, self.conversation, query=query, workspace=self.workspace,
                               context_handle=self.handle, compact=compact)
        return [c["knowledge_id"] for c in fixtures.ContextDedupTests.formal_cards(text)]

    def test_siblings_never_refill_on_repeat_or_restore(self):
        target = self.publish("quartz")
        for other in ("tulip", "spruce", "maple", "willow"):
            self.publish(other)
        query = "修复 quartz 交易表列数异常"
        self.assertEqual(self.cards(query), [target])
        self.assertEqual(self.cards(query), [])
        self.assertEqual(self.cards(query, True), [target])

    def test_wrong_subject_or_edition_is_manual_only(self):
        self.publish("quartz")
        for query in ("修复 quartzalt 交易表列数异常", "修复 quartz 交易表列数异常 第三版",
                      "quartz 第2版和第3版交易表列数异常", "quartz.csv 交易表列数异常"):
            with self.subTest(query=query):
                self.assertTrue(self.r.search(self.p, query)["items"])
                self.assertEqual(self.cards(query, True), [])
        self.assertEqual(len(self.cards("quartz 交易表列数异常 第2版", True)), 1)

    def test_reworded_symptom_requires_independent_evidence(self):
        target = self.publish("quartz")
        self.publish("quartz", "交易表编码异常")
        self.assertEqual(self.cards("quartz 的订单数据读取后只有一列，如何解决？"), [target])
        self.assertEqual(self.cards("quartz 的 CSV 导入后全部字段挤在第一列", True), [target])
        for query in ("quartz 的订单数据太大，怎么处理？", "quartz.csv 导入后只有一列", "quartz 界面只有一列",
                      "quartz 与 willow 的 CSV 导入后只有一列",
                      "quartz 的订单数据第三版读入后只剩一列", "quartz 并非只有一列，请检查登录"):
            self.assertEqual(self.cards(query, True), [])

    def test_ambiguous_symptom_does_not_pick_a_table_or_edition(self):
        self.publish("quartz")
        self.publish("quartz", "账户表列数异常")
        self.assertEqual(self.cards("quartz 的数据读取后只有一列，如何解决？"), [])
        self.assertEqual(self.cards("修复交易表列数异常", True), [])

    def test_shared_product_timeout_does_not_cross_actions(self):
        target = self.publish("quartz", "登录超时")
        self.assertEqual(self.cards("quartz 导出文件等待时间过长，怎么解决？"), [])
        self.assertEqual(self.cards("quartz 登录一直等待时间过长，该如何排查？"), [target])

    def test_reported_symptom_is_not_promoted(self):
        self.publish("quartz", level="reported")
        self.assertEqual(self.cards("quartz 的订单数据读取后只有一列，如何解决？"), [])
