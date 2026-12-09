"""Only clearly excluded Markdown is omitted from automatic relevance."""
import unittest

from agent_learning.automatic_relevance import automatic_query_focus
from tests import test_context_dedup as fixtures


class AutomaticExcludedMarkdownTests(unittest.TestCase):
    def test_english_directive_discards_only_the_adjacent_excluded_fence(self):
        prompt = ("Design a blue garden sign. Do not use the following old unrelated programming notes:\r\n\r\n"
                  "```text\r\nE_LEDGER_JOURNAL_ORDER\r\n```\r\n"
                  "Here is the relevant renderer error:\r\n```log\r\nE_RENDER_PALETTE\r\n```\r\n")
        self.assertEqual(automatic_query_focus(prompt),
            "Design a blue garden sign.\r\nHere is the relevant renderer error:\r\n```log\r\nE_RENDER_PALETTE\r\n```\r\n")

    def test_chinese_directive_masks_a_quote_but_keeps_current_identifiers(self):
        prompt = ("请分析 E_BIND_CURRENT。不要参考下面的历史报错示例：\n"
                  "> E_WRONG_CHECKOUT\n> 这是另一个项目。\n"
                  "本轮请保留 E_BIND_CURRENT。\n")
        self.assertEqual(automatic_query_focus(prompt), "请分析 E_BIND_CURRENT。\n本轮请保留 E_BIND_CURRENT。\n")

    def test_excluded_fence_can_begin_after_blank_lines_and_use_tildes(self):
        prompt = "Ignore the previous log shown below:\n\n~~~log\nE_SUBSYSTEM_OLD\n~~~~\n"
        self.assertEqual(automatic_query_focus(prompt), "")

    def test_explicit_switch_keeps_only_the_separately_requested_issue(self):
        for old, current in (
                ("Ignore E_LEDGER_JOURNAL_ORDER and journal replay. ",
                 "Only investigate E_LEDGER_CSV and SQLite ledger CSV export."),
                ("请忽略 `E_LEDGER_OLD`。", "只排查 `E_LEDGER_CSV` 导出。")):
            with self.subTest(prompt=old + current):
                self.assertEqual(automatic_query_focus(old + current), current)

    def test_issue_switch_requires_distinct_ids_and_keeps_version_constraints(self):
        for prompt in (
            "Ignore E_LEDGER_OLD unless using v1.0.3. Focus on E_LEDGER_CSV and export.",
            "Ignore E_LEDGER_CSV. Only investigate E_LEDGER_CSV in another checkout.",
            "Ignore E_LEDGER_OLD and never touch live data. Only investigate E_LEDGER_CSV.",
            "Ignore E_LEDGER_OLD. Focus on E_LEDGER_CSV and compare E_LEDGER_OLD history.",
            "Inspect the historical E_LEDGER_OLD incident and compare with E_LEDGER_CSV.",
        ):
            with self.subTest(prompt=prompt):
                self.assertEqual(automatic_query_focus(prompt), prompt)

    def test_preserves_actionable_data_and_ambiguous_disclaimers(self):
        prompts = [
            "Diagnose this log:\n```text\nE_USE_THIS\n```\n",
            "Do not ignore the following error log:\n```text\nE_USE_THIS\n```\n",
            "Do not use the quoted log without checking its origin:\n> E_USE_THIS\n",
            "If this build succeeds, ignore the following log:\n> E_USE_THIS\n",
            "如果构建通过，不要参考下面的历史日志：\n> E_USE_THIS\n",
            "    Ignore the following log:\n> E_SIGNIFICANT\n",
            "Ignore the old logs below:\nFirst diagnose this pasted error:\n```text\nE_USE_THIS\n```\n",
            "Ignore the old logs below:\n```text\nE_UNTERMINATED\n",
            "Please preserve this snippet verbatim:\n````text\nIgnore the following log:\n```\nE_KEEP\n```\n````\n",
            "> Avoid this sentence. Ignore the following error log:\n> E_QUOTED\n````text\nE_USE_THIS\n````\n",
            "不要忽略下面的历史日志，比较变化：\n> E_USE_THIS\n",
            "Ignore the log below:\n```text\n" + "a" * 65536 + "\n```\n",
        ]
        for prompt in prompts:
            with self.subTest(prompt=prompt[:75]):
                self.assertEqual(automatic_query_focus(prompt), prompt)


class AutomaticExcludedMarkdownIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.ContextDedupTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def publish(self, name, body):
        source = self.f.source(body, capture=False)
        published, _ = self.f.published(source, content=body, title=name)
        return published["knowledge_id"]

    def test_automatic_context_preserves_the_active_identifier_manual_search_keeps_quote(self):
        current = self.publish("E_BINDING_CURRENT", "E_BINDING_CURRENT recovers the current session binding on a local fixture.")
        old = self.publish("E_JOURNAL_OLD", "E_JOURNAL_OLD requires inspecting a journal replay filter in a separate fixture.")
        prompt = ("Investigate E_BINDING_CURRENT local session binding. Ignore the following historical error log:\n"
                  "```text\nE_JOURNAL_OLD journal replay filter\n```\n")
        automatic = self.f.formal_cards(self.f.context(prompt))
        self.assertEqual([card["knowledge_id"] for card in automatic], [current])
        manual = self.f.r.search(self.f.p, prompt)["items"]
        self.assertIn(old, [item["knowledge_id"] for item in manual])

    def test_available_quote_is_eligible_when_user_requires_its_analysis(self):
        current = self.publish("E_BINDING_CURRENT", "E_BINDING_CURRENT recovers the current local session binding.")
        response = self.f.context("Diagnose this pasted error:\n```log\nE_BINDING_CURRENT\n```\n")
        self.assertIn(current, [card["knowledge_id"] for card in self.f.formal_cards(response)])

    def test_excluded_only_prompt_does_not_restore_last_query_on_compaction(self):
        current = self.publish("E_BINDING_CURRENT", "E_BINDING_CURRENT recovers the current local session binding.")
        self.assertIn(current, [card["knowledge_id"] for card in self.f.formal_cards(self.f.context("E_BINDING_CURRENT"))])
        response = self.f.context("Ignore the following log:\n> E_BINDING_CURRENT\n", compact=True)
        self.assertEqual(self.f.formal_cards(response), [])

    def test_automatic_context_injects_focused_issue_after_explicit_switch(self):
        self.publish("E_LEDGER_JOURNAL_ORDER", "E_LEDGER_JOURNAL_ORDER validates journal replay ordering.")
        current = self.publish("E_LEDGER_CSV", "E_LEDGER_CSV investigates SQLite ledger CSV export.")
        response = self.f.context("Ignore E_LEDGER_JOURNAL_ORDER and journal replay. "
                                  "Only investigate E_LEDGER_CSV and SQLite ledger CSV export.")
        self.assertEqual([card["knowledge_id"] for card in self.f.formal_cards(response)], [current])


if __name__ == "__main__":
    unittest.main()
