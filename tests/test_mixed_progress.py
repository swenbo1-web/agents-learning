"""Recovery may change the order of evidence, never its authority or scope."""
import sqlite3
import unittest
from unittest.mock import patch

from tests import test_progress_recovery as recovery


class MixedProgressTests(unittest.TestCase):
    base = recovery.ProgressRecoveryTests
    setUp = base.setUp
    runtime = base.runtime
    record = base.record
    begin = base.begin
    restore = base.restore
    history_displays = base.history_displays
    cards = staticmethod(base.cards)
    GOAL = base.GOAL
    OLD = (base.OLD + "\n第九阶段和第十阶段增加了两组实验。"
           "\n如果按覆盖率计算，完成度约为八成。")
    PRIOR = base.PRIOR

    def test_same_subject_delivery_takes_the_one_slot_in_all_adapters(self):
        for host in ("codex", "dsh", "antigravity"):
            with self.subTest(host=host):
                if host != "codex":
                    self.r, self.p = self.runtime(host)
                self.r.config["work_memory"]["max_items"] = 1
                old = self.record(self.OLD)
                prior = self.record(self.PRIOR)
                outputs = list(self.history_displays(self.r, self.p, self.GOAL, new_task=True))
                for output in outputs[0 if host == "antigravity" else 1:]:
                    card, = self.cards(output)
                    self.assertEqual(card["memory_id"], prior)
                    self.assertTrue(card["read_required"])
                    self.assertEqual(card["validation_level"], "reported")
                    self.assertNotIn("reference_role", card)
                    self.assertLessEqual(len(output), self.r.config["injection_max_chars"])
                self.assertIn("覆盖率", self.r.work_read(self.p, old)["content"])

    def test_initial_goal_protects_qualifications_without_changing_ordinary_ranking(self):
        for host in ("codex", "dsh"):
            for clause in ("", "更正，前面的结论已作废。"):
                with self.subTest(host=host, clause=clause):
                    self.serial += 1
                    self.r, self.p = self.runtime(host)
                    old = self.record(self.OLD + clause)
                    self.record(self.PRIOR)
                    first = next(self.history_displays(self.r, self.p, self.GOAL, new_task=True))
                    card = self.cards(first)[0]
                    self.assertEqual(card["memory_id"], old)
                    self.assertNotIn("reference_status", card)
                    self.assertIn(clause or "第八阶段完成", card["summary"])

    def test_mixed_background_keeps_a_pointer_and_manual_history(self):
        old = self.record(self.OLD)
        prior = self.record(self.PRIOR)
        c = self.begin()
        for _ in range(3):
            cards = self.cards(self.restore(c))
            self.assertEqual([x["memory_id"] for x in cards], [prior, old])
            self.assertIn("参照可靠性", cards[0]["summary"])
            self.assertEqual(cards[1]["reference_status"], "historical")
            self.assertNotIn("summary", cards[1])
        self.assertIn(old, self.restore(c, query="回顾 K8 和 K3 的第八阶段整体进度和采样误差。"))
        self.assertIn(old, {x["memory_id"] for x in self.r.work_search(self.p, self.GOAL)["items"]})

    def test_single_report_stays_useful_without_a_better_match(self):
        old = self.record(self.OLD)
        card, = self.cards(self.restore(self.begin()))
        self.assertEqual(card["memory_id"], old)
        self.assertTrue(card.get("summary"))
        self.assertNotIn("reference_status", card)

    def test_different_reports_for_one_old_stage_do_not_crowd_out_a_correction(self):
        self.r.config["work_memory"].update(max_items=4, max_context_chars=1900)
        correction = self.record(self.OLD + "\n更正，此结论已撤回。")
        reports = [self.record(self.OLD + f"第{i}份补充报告。") for i in range(1, 4)]
        prior = self.record(self.PRIOR)
        cards = self.cards(self.restore(self.begin()))
        self.assertEqual({x["memory_id"] for x in cards[:2]}, {prior, correction})
        pointers = [x for x in cards if x.get("reference_status") == "historical"]
        self.assertEqual(len(pointers), 1)
        self.assertIn(pointers[0]["memory_id"], reports)
        for memory in reports:
            self.assertIn("补充报告", self.r.work_read(self.p, memory)["content"])
        shown = {x[0] for x in self.r.db.execute("SELECT memory_id FROM work_exposures WHERE project=?", (self.p,))}
        self.assertEqual(shown.intersection(reports), {pointers[0]["memory_id"]})

    def test_repeated_opening_cannot_hide_a_late_correction_below_the_slot_limit(self):
        self.r.config["work_memory"].update(max_items=2, max_context_chars=900)
        for same in (True, False):
            session = "copies-" + str(same)
            lead = self.OLD if same else self.OLD.replace("一、", "二、")
            correction = self.record(lead + "更正，这条进度已撤回。", session=session)
            for n in range(4):
                self.record(self.OLD + f"附表{n}。", session=session)
            prior = self.record(self.PRIOR, session=session)
            cards = self.cards(self.restore(self.begin(session=session)))
            self.assertIn(prior, {x["memory_id"] for x in cards})
            if same:
                self.assertEqual(cards[0]["memory_id"], correction)
                self.assertIn("已撤回", cards[0]["summary"])
            else:
                self.assertNotIn(correction, {x["memory_id"] for x in cards})

    def test_active_task_handoff_wins_the_only_slot(self):
        self.r.config["work_memory"]["max_items"] = 1
        self.record(self.OLD)
        self.record(self.PRIOR)
        c = self.begin()
        task = self.r.task(self.p, c)
        with self.r.transaction():
            event, _ = self.r._event(self.p, c, "Stop", {"last_assistant_message": "下一步需要校准仪器。"},
                                     task_id=task["id"], task_revision=task["revision"], outcome="reported")
            pending = self.r._work_capture_event(self.p, event["id"], self.workspace)
        card, = self.cards(self.restore(c))
        self.assertEqual(card["memory_id"], pending["memory_id"])
        self.assertEqual(card["reference_role"], "task_handoff")

    def test_no_stage_no_order_change_and_explicit_history_stays_available(self):
        self.record(self.OLD)
        self.record(self.PRIOR)
        c = self.begin(self.GOAL.replace("第十八阶段", ""))
        first = self.cards(self.restore(c))[0]
        self.assertIn("第八阶段", first["summary"])
        self.assertNotIn("reference_status", first)

    def test_latest_heading_requires_a_matching_delivered_event(self):
        for number, change in enumerate(("task_write_version=task_write_version+1", "capture_digest='stale'",
                                         "created=created-1")):
            with self.subTest(change=change):
                session = "event-" + str(number)
                old = self.record(self.OLD, session=session)
                prior = self.record(self.PRIOR, session=session)
                self.r.db.execute(f"UPDATE events SET {change} WHERE project=? "
                                  "AND id=(SELECT event_id FROM work_memories WHERE project=? AND id=?)",
                                  (self.p, self.p, prior))
                self.assertEqual(self.cards(self.restore(self.begin(session=session)))[0]["memory_id"], old)

    def test_equal_timestamps_do_not_imply_a_unique_latest_delivery(self):
        old = self.record(self.OLD)
        other = self.record(self.PRIOR.replace("精密装配语言", "油压检测工作"))
        prior = self.record(self.PRIOR)
        self.r.db.execute("UPDATE work_memories SET created=(SELECT created FROM work_memories WHERE id=?) WHERE id=?",
                          (prior, other))
        self.assertEqual(self.cards(self.restore(self.begin()))[0]["memory_id"], old)

    def test_rank_requires_recent_delivered_local_evidence_on_the_same_subject(self):
        other = self.root / "other"
        other.mkdir()
        for i, (new, kwargs) in enumerate((
                (self.PRIOR, {"delivered": False}), (self.PRIOR, {"workspace": other}),
                (self.PRIOR, {"session": "another"}), (self.PRIOR, {"completion": "partial"}),
                (self.PRIOR.replace("精密装配语言", "油压检测工作"), {}),
                (self.PRIOR.replace("K8 精密", "K3 精密"), {}),
                (self.PRIOR.replace("第十七", "第十一"), {}),
                (self.PRIOR.replace("已完成", "准备启动"), {}),
                (self.PRIOR.replace("已完成", "并非已完成"), {}),
                (self.PRIOR.replace("已完成", "尚未完成"), {}))):
            with self.subTest(i=i):
                # Keep the small one-slot FTS pool independent in every case.
                self.serial += 1
                self.r, self.p = self.runtime()
                self.r.config["work_memory"]["max_items"] = 1
                session = "negative-" + str(i)
                old = self.record(self.OLD, session=session)
                self.record(new, **{"session": session, **kwargs})
                card, = self.cards(self.restore(self.begin(session=session)))
                self.assertEqual(card["memory_id"], old)
                self.assertTrue(card.get("summary"))

    def test_delivery_does_not_hide_its_own_retraction(self):
        self.record(self.OLD)
        change = "更正，前面声称已通过的结论作废。"
        prior = self.record(self.PRIOR + "\n试验过程。" * 7 + "\n" + change)
        cards = self.cards(self.restore(self.begin()))
        card = next(x for x in cards if x["memory_id"] == prior)
        if card.get("summary"):
            self.assertIn(change, card["summary"])
        else:
            self.assertNotIn("已完成", card["title"])
            self.assertIn("核对", card["title"])

    def test_a_qualification_inside_the_heading_must_not_disable_preview_protection(self):
        for n, clause in enumerate(("更正，原结论作废。", "必须先核对数据。", "如果按说明修改源文件，覆盖率达到80%。")):
            session = "heading-" + str(n)
            message = self.PRIOR.replace("结果。\n", "结果。" + "过程。" * 27 + clause + "\n")
            self.record(message, session=session)
            card, = self.cards(self.restore(self.begin(session=session)))
            self.assertNotIn("已完成", card["title"])
            self.assertEqual(card.get("summary"), message)

    def test_visible_retraction_at_opposite_edge_protects_the_whole_message(self):
        for i in range(4):
            session = f"seg-{i}"
            self.record(self.OLD + "过程记录。" * 490 + "更正，第八阶段的结论已作废。", session=session)
            self.record(self.PRIOR, session=session)
            output = self.restore(self.begin(session=session))
            card = self.cards(output)[0]
            self.assertIn("核对", card["title"])
            self.assertNotIn("开发已进入下一阶段", output)
            self.assertNotEqual(card.get("reference_status"), "historical")

    def test_more_recent_correction_and_active_stage_mention_prevent_a_promotion(self):
        for session, suffix in (("later", ""), ("current", "第十八阶段使用不同的试验来源。")):
            old = self.record(self.OLD + suffix, session=session)
            self.record(self.PRIOR, session=session)
            if session == "later":
                self.record("K8 精密装配语言第十七阶段更正，原始读数有误。", session=session)
            cards = self.cards(self.restore(self.begin(session=session)))
            self.assertEqual(cards[0]["memory_id"], old)
            self.assertTrue(cards[0]["summary"])
            self.assertNotEqual(cards[0].get("reference_status"), "historical")

    def test_retraction_without_any_matching_keyword_stops_the_promotion(self):
        for source in ("user", "assistant"):
            with self.subTest(source=source):
                self.r.config["work_memory"]["max_items"] = 1
                old = self.record(self.OLD, session=source)
                self.record(self.PRIOR, session=source)
                message = "更正，刚才的全部结论作废。"
                if source == "assistant":
                    self.record(message, session=source)
                else:
                    with self.r.transaction():
                        event, _ = self.r._event(self.p, self.r.host_conversation(source), "UserPromptSubmit",
                                                 {"prompt": message}, outcome="reported")
                        self.r._work_capture_event(self.p, event["id"], self.workspace)
                card, = self.cards(self.restore(self.begin(session=source)))
                self.assertEqual(card["memory_id"], old)
                self.assertNotIn("reference_status", card)

    def test_failed_recency_check_preserves_ordinary_matches(self):
        old = self.record(self.OLD)
        self.record(self.PRIOR)
        c = self.begin()
        with patch.object(self.r, "_latest_stage_match", side_effect=sqlite3.OperationalError("interrupted")):
            self.assertEqual(self.cards(self.restore(c))[0]["memory_id"], old)

    def test_retraction_between_selection_and_output_cancels_the_promoted_card(self):
        self.record(self.OLD)
        prior = self.record(self.PRIOR)
        c = self.begin()
        validate = self.r.work_validate_items
        selected = []

        def retract(project, items, **kwargs):
            selected.extend(item["memory_id"] for item in items)
            event, _ = self.r._event(project, c, "UserPromptSubmit",
                                      {"prompt": "更正，刚才的全部结论作废。"}, outcome="reported")
            self.r._work_capture_event(project, event["id"], self.workspace)
            return validate(project, items, **kwargs)

        with patch.object(self.r, "work_validate_items", retract):
            output = self.restore(c)
        self.assertEqual(selected[0], prior)
        self.assertNotIn(prior, output)
        self.assertFalse(self.r.db.execute("SELECT 1 FROM work_exposures WHERE memory_id=?", (prior,)).fetchone())

    def test_clipped_local_reports_and_matching_first_segments_do_not_take_two_slots(self):
        self.record(self.OLD + "过程详述。" * 310)
        prior = self.record(self.PRIOR + "试验数据。" * 310)
        output = self.restore(self.begin())
        cards = self.cards(output)
        self.assertIn("第十七阶段", cards[0]["title"])
        self.assertTrue(cards[0]["read_required"])
        self.assertNotIn("task_handoff", output)
        self.assertNotIn("截至精密装配语言第八阶段", output)
        self.assertLessEqual(len(cards), 2)
        self.assertEqual(len({x["memory_id"] for x in cards}), len(cards))
        self.assertIn("第十七阶段", self.r.work_read(self.p, prior)["content"])

    def test_old_progress_with_late_correction_or_constraint_never_shows_the_bare_claim(self):
        for i, guard in enumerate(("必须保留原始标定表。", "更正，前述结论已作废。", "反例来自独立实验。")):
            with self.subTest(guard=guard):
                session = "guard-" + str(i)
                old = self.record(self.OLD + "\n\n" + guard, session=session)
                self.record(self.PRIOR, session=session)
                card = self.cards(self.restore(self.begin(session=session)))[0]
                self.assertEqual(card["memory_id"], old)
                self.assertIn(guard, card["summary"])
                self.assertTrue(card["read_required"])

    def test_warning_too_long_for_the_card_uses_a_neutral_locator(self):
        old = self.record(self.OLD + "\n\n更正，" + "旧数据有误。" * 60)
        self.record(self.PRIOR)
        card = self.cards(self.restore(self.begin()))[0]
        self.assertEqual(card["memory_id"], old)
        self.assertIn("核对", card["title"])
        self.assertNotIn("summary", card)
        self.assertTrue(card["read_required"])

    def test_small_budget_does_not_cut_off_a_correction_or_replay_the_title_claim(self):
        self.r.config["work_memory"]["max_context_chars"] = 260
        self.record(self.PRIOR + "\n更正，原来的结论已撤回。")
        card, = self.cards(self.restore(self.begin()))
        self.assertIn("核对", card["title"])
        self.assertNotIn("已完成", card["title"])
        self.assertNotIn("summary", card)
        self.assertTrue(card["read_required"])

    def test_english_subject_uses_the_same_recovery_rule(self):
        goal = "Improve invoice reconciliation phase 6 with month end tax rounding checks"
        for session, scope in (("full", "month end "), ("incomplete", "")):
            old = self.record("## Invoice reconciliation progress\nAs of phase 2, month end tax rounding checks "
                              "covered invoices. Phase 3 would improve month end tax rounding checks.", session=session)
            prior = self.record("Invoice reconciliation phase 5 completed.\nInvoice reconciliation "
                                + scope + "tax rounding checks passed.", session=session)
            output = self.restore(self.begin(goal, session=session))
            self.assertEqual(self.cards(output)[0]["memory_id"], prior if scope else old)
            if scope:
                self.assertNotIn("As of phase 2", output)
            else:
                self.assertNotIn(prior, output)
            self.assertIn("Phase 3", self.r.work_read(self.p, old)["content"])
