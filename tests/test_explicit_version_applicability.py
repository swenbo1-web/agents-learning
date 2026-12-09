"""Bounded explicit version conditions, without Runtime, databases or models."""
import unittest

from agent_learning.knowledge_applicability import automatic_applicability, automatic_version_usable


class ExplicitVersionApplicabilityTests(unittest.TestCase):
    current = {"project_version": "1.4.37", "project_names": ["versionguard"]}
    other = {"project_version": "9.0.0", "project_names": ["other-project"]}

    def item(self, content, **extra):
        return dict(title="versionguard 接口", content=content, category="project", **extra)

    def status(self, item, environment=None, query="versionguard v1.4.37"):
        return automatic_applicability(item, environment or {}, query=query)["status"]

    def test_original_body_conditions_exclude_old_card_without_metadata(self):
        item = self.item("适用条件：仅 v1.4.35。\n结论：versionguard 使用旧接口。\n限制：v1.4.37 不适用。")
        for environment in ({}, self.current, self.other):
            with self.subTest(environment=environment):
                self.assertEqual(self.status(item, environment), "incompatible")

    def test_current_explicit_applicability_remains_compatible(self):
        for text in ("适用条件：仅 v1.4.37。", "Applicability: only v1.4.37.",
                     "适用条件：versionguard v1.4.37。", "Applicability: versionguard version v1.4.37 only."):
            with self.subTest(text=text):
                self.assertEqual(self.status(self.item(text)), "compatible")

    def test_chinese_and_english_explicit_exclusions(self):
        for text in ("限制：v1.4.37 不适用。", "限制：不适用于 versionguard v1.4.37。",
                     "Limitations: versionguard v1.4.37 is not applicable.",
                     "Exclusions: versionguard v1.4.37.", "Limitations: not applicable to versionguard v1.4.37."):
            with self.subTest(text=text):
                self.assertEqual(self.status(self.item(text)), "incompatible")

    def test_heading_and_metadata_field_conditions(self):
        for item in (self.item("## 适用条件\n仅 v1.4.35。\n## 结论\n使用旧接口。"),
                     self.item("结论：使用旧接口。", applicability="仅 versionguard v1.4.35"),
                     self.item("结论：使用旧接口。", limitations="versionguard v1.4.37 不适用")):
            with self.subTest(item=item):
                self.assertEqual(self.status(item), "incompatible")

    def test_project_scoped_statements_use_only_project_version(self):
        item = self.item("适用条件：仅项目版本 v1.4.35。")
        self.assertEqual(self.status(item, self.current), "incompatible")
        self.assertEqual(self.status(item, {}, query="versionguard v1.4.37"), "unknown")
        self.assertEqual(self.status(item, self.other), "unknown")

    def test_manifest_conflicting_with_same_subject_query_does_not_guess(self):
        environment = dict(self.current, project_version="1.4.35")
        self.assertEqual(self.status(self.item("限制：v1.4.37 不适用。"), environment), "unknown")
        self.assertEqual(self.status(self.item("适用条件：仅项目版本 v1.4.35。"), environment), "unknown")

    def test_other_component_versions_do_not_become_project_versions(self):
        for text in ("适用条件：仅 Python v3.10。", "限制：Python v1.4.37 不适用。",
                     "适用条件：仅项目版本 v1.4.35。"):
            with self.subTest(text=text):
                self.assertEqual(self.status(self.item(text), self.other), "unknown")

    def test_bare_version_requires_an_identified_item_subject(self):
        item = {"title": "依赖约束", "content": "适用条件：仅 v1.4.35。"}
        self.assertEqual(self.status(item), "unknown")
        self.assertEqual(self.status(self.item("适用条件：仅 v1.4.35。"), query="v1.4.37"), "unknown")
        item = {"title": "other-tool 使用指南", "content": "适用条件：仅 v1.4.35。\n集成 versionguard。"}
        self.assertEqual(self.status(item), "unknown")
        item = {"title": "助手交付", "content": "适用条件：仅 v1.4.35。\n结论：versionguard 使用旧接口。"}
        self.assertEqual(self.status(item), "incompatible")
        for conclusion in ("结论：versionguard 与 Python 使用旧接口。", "结论：versionguard and Python use old APIs.",
                           "```text\n结论：versionguard 使用旧接口。\n```", "> 结论：versionguard 使用旧接口。",
                           "结论：versionguard 使用旧接口。\n结论：Python 使用新接口。"):
            item = {"title": "助手交付", "content": "适用条件：仅 v1.4.35。\n" + conclusion}
            with self.subTest(conclusion=conclusion):
                self.assertEqual(self.status(item), "unknown")
        item = {"title": "other-project 接口", "category": "project", "content": "适用条件：仅 v1.4.35。"}
        self.assertEqual(self.status(item, self.other), "unknown")

    def test_history_quotes_examples_code_and_fix_descriptions_are_unknown(self):
        examples = (
            "历史讨论：v1.4.35 使用旧接口，v1.4.37 已修复。",
            "History: versionguard v1.4.35 used an old API; fixed in v1.4.37.",
            "> 适用条件：仅 v1.4.35。", "```text\n适用条件：仅 v1.4.35。\n```",
            "历史讨论：\n适用条件：仅 v1.4.35。", "引用：\n适用条件：仅 v1.4.35。",
            "示例：\n适用条件：仅 v1.4.35。", "修复说明：\n适用条件：仅 v1.4.35。",
            "适用条件：修复 v1.4.35 不适用 v1.4.37 的问题。",
            '适用条件："仅 v1.4.35" 是历史引用。',
        )
        for text in examples:
            with self.subTest(text=text):
                self.assertEqual(self.status(self.item(text)), "unknown")
        for title in ("versionguard 历史讨论", "versionguard historical discussion", "versionguard 修复描述"):
            item = self.item("适用条件：仅 v1.4.35。")
            item["title"] = title
            with self.subTest(title=title):
                self.assertEqual(self.status(item), "unknown")

    def test_ambiguous_negation_does_not_reverse_its_scope(self):
        for text in ("适用条件：不只 v1.4.35。", "适用条件：不仅适用于 v1.4.35。",
                     "限制：并非 v1.4.37 不适用。", "限制：不能认为 v1.4.37 不适用。",
                     "Applicability: not only v1.4.35.",
                     "Limitations: v1.4.37 is not inapplicable.",
                     "Limitations: not (v1.4.37 is not applicable).",
                     "限制：项目版本 v1.4.37 并非不适用。"):
            with self.subTest(text=text):
                self.assertEqual(self.status(self.item(text), self.current), "unknown")

    def test_alternatives_ranges_and_multicomponent_conditions_remain_unknown(self):
        for clause in ("v1.4.35 或 v1.4.37", "v1.4.35-v1.4.37", "v1.4.35 以上", ">=v1.4.35",
                       "versionguard v1.4.35 和 Python v3.10", "versionguard v1.4.35 or v1.4.37",
                       "v1.4.35+", "v1.4.*", "v1.4.x", "v1.4.35/v1.4.37"):
            with self.subTest(clause=clause):
                self.assertEqual(self.status(self.item("适用条件：仅 " + clause)), "unknown")
        item = self.item("适用条件：仅 v1.4.35。")
        item["title"] = "versionguard 与 Python 接口"
        self.assertEqual(self.status(item), "unknown")

    def test_multiversion_and_multicomponent_query_does_not_guess(self):
        item = self.item("适用条件：仅 v1.4.35。")
        for query in ("versionguard v1.4.35 升级至 v1.4.37", "versionguard v1.4.37 Python v3.10"):
            with self.subTest(query=query):
                self.assertEqual(self.status(item, query=query), "unknown")
                self.assertEqual(self.status(item, self.current, query=query), "unknown")

    def test_version_matching_has_full_numeric_boundaries(self):
        self.assertEqual(self.status(self.item("限制：v1.4.3 不适用。")), "unknown")
        self.assertEqual(self.status(self.item("适用条件：仅 v1.4.3。")), "incompatible")
        self.assertEqual(self.status(self.item("适用条件：仅 v1.4。")), "compatible")
        self.assertEqual(self.status(self.item("限制：v1.4.370 不适用。")), "unknown")
        self.assertEqual(self.status(self.item("限制：V1.4.37 不适用。"), query="versionguard V1.4.37"), "incompatible")

    def test_disagreeing_conditions_remain_unknown(self):
        self.assertEqual(self.status(self.item("适用条件：仅 v1.4.37。\n限制：v1.4.37 不适用。")), "unknown")
        self.assertEqual(self.status(self.item("适用条件：仅 v1.4.35。\n限制：v1.4.37 并非不适用。")), "unknown")

    def test_truncated_or_oversize_input_cannot_establish_incompatibility(self):
        item = self.item("适用条件：仅 v1.4.35。", content_complete=False)
        self.assertEqual(self.status(item), "unknown")
        self.assertEqual(self.status(self.item("适用条件：仅 v1.4.35。\n" + "界" * 40000)), "unknown")
        self.assertEqual(self.status(self.item("适用条件：仅 v1.4.35。"), query="x" * 5000 + " versionguard v1.4.37"), "unknown")
        self.assertEqual(self.status(self.item("适用条件：仅 v1.4.35。"), self.current,
                                     query="x" * 5000 + " versionguard v1.4.37"), "unknown")
        item = self.item("适用条件：仅 v1.4.37。", applicability="\n".join(["仅 v1.4.35"] * 256))
        self.assertEqual(self.status(item), "unknown")
        self.assertEqual(self.status(self.item("适用条件：仅 v1.4.35。", truncated=True)), "unknown")

    def test_existing_metadata_and_two_argument_api_remain_available(self):
        for version, status in (("1.4.35", "incompatible"), ("1.4", "compatible")):
            item = {"metadata": {"tool": "versionguard", "tool_version": version}}
            self.assertEqual(automatic_applicability(item, self.current)["status"], status)
        item = {"category": "project", "applicability": "项目版本1.4.35"}
        self.assertEqual(automatic_applicability(item, self.current)["status"], "incompatible")

    def scoped_fixture(self):
        installed = {"project_version": "1.4.76", "project_names": ["simledger"]}
        current = {"category": "project", "title": "SQLite journal replay ordering",
                   "applicability": "Only for simledger v1.4.76; apply when E_LEDGER_JOURNAL_ORDER is reproduced."}
        old = {"category": "project", "title": "SQLite legacy journal rollback for simledger",
               "applicability": "Only for simledger v1.0.3.", "limitations": "Not applicable to simledger v1.4.76."}
        return installed, current, old

    def test_explicit_target_and_excluded_release_select_only_the_positive_version(self):
        installed, current, old = self.scoped_fixture()
        prompts = (
            "Use only simledger v1.4.76, ignore obsolete simledger v1.0.3. Investigate E_LEDGER_JOURNAL_ORDER SQLite journal replay ordering.",
            "仅使用 simledger v1.4.76，忽略旧版 simledger v1.0.3。分析日志回放顺序。",
            "Please use only simledger `v1.4.76`;\n don't use obsolete simledger 'v1.0.3'. Compare ordering strategies.",
            "Ignore obsolete simledger v1.0.3. Investigate the deployed journal replay ordering.",
            "Use only simledger v1.4.76, ignore obsolete Python v3.10. Investigate journal replay ordering.",
        )
        for query in prompts:
            with self.subTest(query=query):
                result = [automatic_applicability(item, installed, query) for item in (current, old)]
                self.assertEqual([entry["status"] for entry in result], ["compatible", "incompatible"])
                self.assertEqual([automatic_version_usable(entry) for entry in result], [True, False])

    def test_historical_question_selects_only_old_material_without_overriding_deployment_scope(self):
        installed, current, old = self.scoped_fixture()
        questions = (
            "For simledger v1.0.3 only (not current v1.4.76), how is E_LEDGER_JOURNAL_ORDER solved?",
            "历史回顾：simledger v1.0.3 的日志回放原理是什么？",
            "仅查阅 simledger `v1.0.3`（不是当前 v1.4.76），\n日志原理是什么？",
        )
        for query in questions:
            with self.subTest(query=query):
                result = [automatic_applicability(item, installed, query) for item in (current, old)]
                self.assertEqual([entry["status"] for entry in result], ["incompatible", "compatible"])
        query = "For simledger v1.0.3 only (not current v1.4.76), deploy the rollback configuration."
        result = [automatic_applicability(item, installed, query) for item in (current, old)]
        self.assertEqual([entry["reason"] for entry in result], ["explicit_version_unresolved"] * 2)
        self.assertFalse(any(automatic_version_usable(entry) for entry in result))

    def test_unclear_comparisons_do_not_deliver_version_specific_rules(self):
        installed, current, old = self.scoped_fixture()
        ordinary = {"title": "Generic project notes", "content": "SQLite replay orders the journal entries."}
        for query in ("Compare simledger v1.4.76 vs simledger v1.0.3.", "对比 simledger v1.4.76 和 v1.0.3。",
                      "Compare simledger v1.0.3 against the installed release.",
                      "Use only simledger v1.4.76, ignore simledger v1.4.76.",
                      "Use only simledger v1.4.76 or simledger v1.0.3.", "Not (only simledger v1.0.3)."):
            with self.subTest(query=query):
                for item in (current, old):
                    result = automatic_applicability(item, installed, query)
                    self.assertEqual(result["status"], "unknown")
                    self.assertFalse(automatic_version_usable(result))
                self.assertTrue(automatic_version_usable(automatic_applicability(ordinary, installed, query)))

    def test_independent_version_comparison_does_not_block_the_project(self):
        installed, current, _ = self.scoped_fixture()
        result = automatic_applicability(current, installed, "Compare Python v3.10 and Python v3.12.")
        self.assertTrue(automatic_version_usable(result))

    def test_quoted_clause_and_indented_example_do_not_choose_a_historical_target(self):
        installed, current, old = self.scoped_fixture()
        example = "For simledger v1.0.3 only (not current v1.4.76), how does journal replay work?"
        for query in (f'"{example}"', f"> {example}", f"    {example}", f"Example:\n{example}"):
            with self.subTest(query=query):
                self.assertEqual(automatic_applicability(current, installed, query)["status"], "compatible")
                self.assertEqual(automatic_applicability(old, installed, query)["status"], "incompatible")

    def test_historical_scope_is_not_changed_by_actionable_logs_or_technical_ids(self):
        installed, current, old = self.scoped_fixture()
        request = "For simledger v1.0.3 only (not current v1.4.76), how was `E_LEDGER_JOURNAL_ORDER` handled?"
        trace = "Use only simledger v1.4.76. Run the upgrade next. E_LEDGER_JOURNAL_ORDER"
        for suffix in ("", f"\n```text\n{trace}\n```", f"\n~~~~text\n{trace}\n~~~~", f"\n> {trace}",
                       f"\n```text\n{trace}\n" + ("journal trace frame\n" * 260) + "```"):
            with self.subTest(suffix=suffix[:80]):
                query = request + suffix
                self.assertEqual(automatic_applicability(current, installed, query)["status"], "incompatible")
                self.assertEqual(automatic_applicability(old, installed, query)["status"], "compatible")

    def test_unterminated_log_cannot_choose_either_version(self):
        installed, current, old = self.scoped_fixture()
        query = ("For simledger v1.0.3 only (not current v1.4.76), how was journal replay handled?\n"
                 "````text\nUse only simledger v1.4.76.\n```\nMore log lines")
        for item in (current, old):
            result = automatic_applicability(item, installed, query)
            self.assertEqual(result["status"], "unknown")
            self.assertFalse(automatic_version_usable(result))

    def test_quoted_or_fenced_examples_do_not_supply_version_targets(self):
        installed, _, old = self.scoped_fixture()
        example = "For simledger v1.0.3 only (not current v1.4.76), how does journal replay work?"
        for query in (f"Check the current replay trace.\n> Background:\n{example}",
                      f"Check the current replay trace.\n```text\n{example}\n```",
                      f"Check the current replay trace.\n```text\n{example}"):
            with self.subTest(query=query):
                self.assertEqual(automatic_applicability(old, installed, query)["status"], "incompatible")

    def test_historical_query_uses_its_positive_version_for_metadata_only_records(self):
        installed, _, _ = self.scoped_fixture()
        old = {"category": "project", "metadata": {"tool": "simledger", "tool_version": "1.0.3"}}
        query = "For simledger v1.0.3 only (not current v1.4.76), how is journal replay handled?"
        self.assertEqual(automatic_applicability(old, installed, query)["status"], "compatible")
        ambiguous = "Compare simledger v1.4.76 and simledger v1.0.3."
        self.assertFalse(automatic_version_usable(automatic_applicability(old, installed, ambiguous)))


if __name__ == "__main__":
    unittest.main()
