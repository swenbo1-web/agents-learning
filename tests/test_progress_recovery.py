"""Keep old status reports from occupying the recovery budget."""
import json
import unittest

from agent_learning.compact_progress import earlier_snapshot, recovery_stage
from agent_learning.work_memory import _WorkReader
from tests import test_automatic_action_relevance as hosts
from tests import test_stage_transition as fixtures


class ProgressRecoveryTests(unittest.TestCase):
    setUp = fixtures.StageTransitionTests.setUp
    runtime = fixtures.StageTransitionTests.runtime
    record = fixtures.StageTransitionTests.record
    begin = fixtures.StageTransitionTests.begin
    restore = fixtures.StageTransitionTests.restore
    history_displays = hosts.AutomaticActionRelevanceTests.history_displays

    GOAL = ("在 K8 精密装配语言第十八阶段推进参照可靠性研究。观察重排、位姿变化和采样误差，建立独立对照。"
            "仅在测试分支操作，不改主线、K3 和正式环境。")
    OLD = ("## 一、K8 当前整体进度\n\n截至精密装配语言第八阶段完成，开发已进入下一阶段。\n"
           "K8 和 K3 采用重排、位姿变化和采样误差，建立独立对照，参照可靠性研究进展 80%。")
    PRIOR = ("**K8 精密装配语言第十七阶段已完成。** 本轮获得了两个值得继续研究的结果。\n"
             "K8 和 K3 均已验证重排会影响参照可靠性。")

    @staticmethod
    def cards(text):
        return [json.loads(s.split("] ", 1)[1]) for s in text.splitlines() if s.startswith("[工作历史] ")]

    def test_old_progress_loses_to_strict_prior_even_with_one_slot(self):
        for host in ("codex", "dsh", "antigravity"):
            with self.subTest(host=host):
                if host != "codex":
                    self.r, self.p = self.runtime(host)
                self.r.config["work_memory"]["max_items"] = 1
                old = self.record(self.OLD)
                prior = self.record(self.PRIOR)
                c = self.begin()
                for _ in range(2):
                    output = (self.r._context(self.p, c, self.GOAL, workspace=self.workspace, delivery="ephemeral")
                              if host == "antigravity" else self.restore(c))
                    cards = self.cards(output)
                    self.assertEqual([x["memory_id"] for x in cards], [prior])
                    self.assertIn("第十七阶段", cards[0]["title"])
                    self.assertIn("参照可靠性", cards[0]["summary"])
                    self.assertTrue(cards[0]["read_required"])
                    self.assertEqual(cards[0]["validation_level"], "reported")
                    self.assertLessEqual(len(output), self.r.config["injection_max_chars"])
                self.assertFalse(self.r.db.execute("SELECT 1 FROM work_exposures WHERE memory_id=?", (old,)).fetchone())

    def test_old_snapshot_is_not_replayed_as_a_second_result(self):
        old = self.record(self.OLD)
        prior = self.record(self.PRIOR)
        c = self.begin()
        for _ in range(3):
            output = self.restore(c)
            self.assertIn(prior, output)
            self.assertNotIn(old, output)
        self.assertIn(old, self.restore(c, query="回顾 K8 和 K3 的第八阶段整体进度和采样误差。"))

    def test_adapter_replays_do_not_add_cards_or_replay_old_progress(self):
        for host in ("codex", "dsh", "antigravity"):
            with self.subTest(host=host):
                if host != "codex":
                    self.r, self.p = self.runtime(host)
                old = self.record(self.OLD)
                prior = self.record(self.PRIOR)
                outputs = list(self.history_displays(self.r, self.p, self.GOAL, new_task=True))
                # Persistent hosts receive an ordinary prompt first. AG
                # provides ephemeral input starting from the first call.
                for output in outputs[0 if host == "antigravity" else 1:]:
                    self.assertNotIn(old, output)
                    self.assertEqual([x["memory_id"] for x in self.cards(output)], [prior])
                    self.assertLessEqual(len(output), self.r.config["injection_max_chars"])

    def test_single_older_snapshot_only_supplies_an_identifiable_history_index(self):
        old = self.record(self.OLD)
        c = self.begin()
        card, = self.cards(self.restore(c))
        self.assertEqual(card["memory_id"], old)
        self.assertIn("第8阶段", card["title"])
        self.assertTrue(card["read_required"])
        self.assertFalse(card.get("summary"))
        self.assertEqual(card["reference_status"], "historical")
        self.assertIn("80%", self.r.work_read(self.p, old)["content"])

    def test_antigravity_short_refresh_keeps_stage_after_a_long_topic(self):
        self.r, self.p = self.runtime("antigravity")
        prior = self.record(self.PRIOR.replace("精密装配语言", "多通道光谱下的独立定位与姿态重排测试及精密装配语言"))
        rendered = [self.cards(output) for output in self.history_displays(self.r, self.p, self.GOAL, new_task=True)]
        self.assertTrue(rendered[0][0]["summary"])
        for cards in rendered[1:]:
            card, = cards
            self.assertEqual(card["memory_id"], prior)
            self.assertNotIn("summary", card)
            self.assertIn("第十七阶段", card["title"])
            self.assertLessEqual(len(card["title"]), 33)

    def test_technical_guidance_constraints_and_corrections_are_not_progress_noise(self):
        for index, extra in enumerate(("必须保留原始标定表。", "更正，反例来自独立试验。", "修复方法是改用基准面。",
                                       "上述结论已作废。", "下一步需要复查进度。")):
            session = "guard-" + str(index)
            old = self.record(self.OLD + extra, session=session)
            self.record(self.PRIOR, session=session)
            card = self.cards(self.restore(self.begin(session=session)))[0]
            self.assertEqual(card["memory_id"], old)
            self.assertTrue(card.get("summary"))

    def test_missing_host_text_keeps_the_original_selection(self):
        c = self.r.host_conversation("reader")
        t = self.r.task_update(self.p, c, "早期装配测试")
        with self.r.transaction():
            event, _ = self.r._event(self.p, c, "Stop", {"last_assistant_message": self.OLD,
                "capture_coverage": {"final": {"truncated": True}}}, task_id=t["id"],
                task_revision=t["revision"], outcome="reported")
            old = self.r._work_capture_event(self.p, event["id"], self.workspace)
        self.record(self.PRIOR)
        card = self.cards(self.restore(self.begin()))[0]
        self.assertEqual(card["memory_id"], old["memory_id"])
        self.assertTrue(card.get("summary"))

    def test_local_clipping_and_its_matching_first_segment_do_not_restore_old_status(self):
        self.r.config["work_memory"]["max_items"] = 1
        self.record(self.OLD + "\n" + "详细过程记录。" * 220)
        prior = self.record(self.PRIOR)
        self.assertTrue(self.r.db.execute(
            "SELECT 1 FROM work_memories WHERE json_extract(body,'$.coverage.segment')=0").fetchone())
        card, = self.cards(self.restore(self.begin()))
        self.assertEqual(card["memory_id"], prior)

    def test_pending_handoff_beats_stale_status_with_exact_module_anchors(self):
        self.r.config["work_memory"]["max_items"] = 1
        self.record(self.OLD)
        c = self.begin()
        t = self.r.task(self.p, c)
        with self.r.transaction():
            event, _ = self.r._event(self.p, c, "Stop", {"last_assistant_message": "下一步需要校准仪器。"},
                                     task_id=t["id"], task_revision=t["revision"], outcome="reported")
            pending = self.r._work_capture_event(self.p, event["id"], self.workspace)
        card, = self.cards(self.restore(c))
        self.assertEqual(card["memory_id"], pending["memory_id"])
        self.assertEqual(card["reference_role"], "task_handoff")

    def test_stage_survives_index_budget(self):
        self.r.config["work_memory"]["max_context_chars"] = 260
        prior = self.record(self.PRIOR)
        index, = self.cards(self.restore(self.begin()))
        self.assertEqual(index["memory_id"], prior)
        self.assertIn("第十七阶段", index["title"])
        self.assertNotIn("summary", index)

    def test_status_needs_an_unambiguous_older_stage_and_no_open_conditions(self):
        text = "Overall progress\nAs of phase 3, sampling is complete. " + "Results. " * 25
        body = dict(type="public_summary", validation_level="reported", title="Overall progress", summary=text)
        self.assertEqual(earlier_snapshot(body, 5), 3)
        self.assertIsNone(earlier_snapshot(body, 4))
        for other in (dict(body, type="user_correction"), dict(body, completion="partial"),
                      dict(body, validation_level="tool_observed"), dict(body, summary=text + "Phase 4 was next."),
                      dict(body, summary=text + "Validation pending."), dict(body, summary=text + "Risk of drift."),
                      dict(body, summary=text.replace("As of", "Since"))):
            self.assertIsNone(earlier_snapshot(other, 8))
        for query in ("Phase 6 progress", "对比第十阶段", "回顾第八阶段", "第八阶段进展", "第三阶段与第五阶段", "继续"):
            self.assertIsNone(recovery_stage(query))

    def test_relative_age_does_not_cross_conversations_worktrees_or_subtasks(self):
        reader = _WorkReader(("reader", None, "active", 2, None), "here", True, 18)
        row = dict(workspace_key="here", conversation="reader", agent=None, task_id="other")
        body = dict(type="public_summary", validation_level="reported", title="整体进度", summary=self.OLD)
        self.assertEqual(reader.snapshot_stage(row, body), 8)
        for other in (dict(row, workspace_key="elsewhere"), dict(row, conversation="other"),
                      dict(row, task_id="active"), dict(row, agent="child"), dict(row, task_id=None)):
            self.assertIsNone(reader.snapshot_stage(other, body))
        self.assertIsNone(reader.snapshot_stage(row, dict(body, assignment_id="other")))
