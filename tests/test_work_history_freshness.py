"""Automatic recall must not turn a prior task's old advice into current policy."""
import json
import unittest
from unittest.mock import patch

from tests import test_work_notice_edges1445 as fixtures


DAY = 86400


class WorkHistoryFreshnessTests(unittest.TestCase):
    setUp = fixtures.WorkNoticeEdgeTests.setUp
    change = fixtures.WorkNoticeEdgeTests.change
    source = fixtures.WorkNoticeEdgeTests.source
    cards = staticmethod(fixtures.WorkNoticeEdgeTests.cards)

    def record(self, text, age=39 * DAY, **options):
        with patch("time.time", return_value=self.now - age):
            return self.source(text, **options)["memory_id"]

    def recall(self, query="edgefocus", **options):
        with patch("time.time", return_value=self.now):
            return self.cards(self.r._context(self.p, self.conversation, query=query,
                context_handle=self.handle, workspace=self.workspace, **options))

    def test_old_background_does_not_leak_through_title_or_occupy_a_slot(self):
        old = self.record("edgefocus 早期方案以速度优先，移除兼容层。")
        self.assertEqual(self.recall(), [])
        self.assertEqual(self.recall(delivery="ephemeral"), [])
        self.assertEqual(self.recall(compact=True), [])
        self.assertIsNone(self.r.db.execute("SELECT 1 FROM work_exposures WHERE project=? AND memory_id=?",
                                           (self.p, old)).fetchone())
        manual = self.r.work_search(self.p, "edgefocus", workspace=self.workspace)["items"]
        self.assertEqual(manual[0]["memory_id"], old)
        self.assertIn("早期方案", manual[0]["summary"])

    def test_boundary_and_current_evidence_take_precedence(self):
        self.record("edgefocus E7712 prior policy", 30 * DAY)
        current = self.record("edgefocus E7712 revised decision", 30 * DAY - 1)
        cards = self.recall("edgefocus E7712")
        self.assertEqual([card["memory_id"] for card in cards], [current])
        self.assertIn("revised decision", cards[0]["summary"])

    def test_burst_of_short_old_answers_does_not_hide_a_longer_current_match(self):
        self.r.config["work_memory"]["max_items"] = 1
        for index in range(15):
            self.record(f"edgefocus {index}")
        target = self.record("edgefocus current summary: " + "longer verification constraints. " * 14, 20)
        self.assertEqual([card["memory_id"] for card in self.recall()], [target])

    def test_a_new_digest_of_old_events_is_still_historical(self):
        with patch("time.time", return_value=self.now - 39 * DAY):
            old = self.source("earlier source")
        event = old["event"]
        with patch("time.time", return_value=self.now - 1):
            record = self.r.record_work_summary(self.p, "review", {
                "title": "edgefocus decision", "summary": "edgefocus E7712 obsolete recommendation"},
                [self.r.work_source_snapshot(self.p, event["id"])], event["conversation"])
        self.assertEqual(self.recall(), [])
        card, = self.recall("E7712")
        self.assertEqual(card["memory_id"], record["memory_id"])
        self.assertNotIn("obsolete", str(card))
        self.assertEqual(card["validation_level"], "model_reported")

    def test_new_partial_matches_cannot_bury_the_requested_error_identifier(self):
        self.r.config["work_memory"]["max_items"] = 1
        old = self.record("edgefocus E7712 previous approach")
        for index in range(15):
            self.record(f"edgefocus unrelated {index}", 10)
        card, = self.recall("edgefocus E7712")
        self.assertEqual(card["memory_id"], old)
        self.assertEqual(card["reference_status"], "historical")
        self.assertNotIn("previous approach", str(card))

    def test_regenerated_summaries_cannot_hide_a_recent_record_for_the_same_file(self):
        self.r.config["work_memory"]["max_items"] = 1
        with patch("time.time", return_value=self.now - 42 * DAY):
            event = self.source("early decision", paths=("alpha.py",))["event"]
        recent = self.record("current decision", 20, paths=("alpha.py",))
        source = self.r.work_source_snapshot(self.p, event["id"])
        with patch("time.time", return_value=self.now - 2):
            for i in range(12):
                self.r.record_work_summary(self.p, f"summary-{i}", {
                    "title": f"alternative {i}", "summary": "obsolete pointer"}, [source], event["conversation"])
        raw = {"tool_name": "Read", "tool_input": {"file_path": "alpha.py"}}
        card, = self.recall(tool_only=True, raw=raw)
        self.assertEqual(card["memory_id"], recent)

    def test_old_summary_from_a_previous_task_in_this_chat_is_background(self):
        payload = {"last_assistant_message": "edgefocus phase one only"}
        with patch("time.time", return_value=self.now - 39 * DAY), self.r.transaction():
            event, _ = self.r._event(self.p, self.conversation, "Stop", payload,
                task_id=self.task["id"], task_revision=self.task["revision"], outcome="reported")
            self.r._work_capture_event(self.p, event["id"], self.workspace, raw=payload)
        self.r.task_update(self.p, self.conversation, "edgefocus phase two", new_task=True,
            expected_task_id=self.task["id"], expected_write_version=self.task["write_version"])
        self.assertEqual(self.recall(), [])

    def test_current_task_exception_requires_the_same_binding_not_a_progress_counter(self):
        payload = {"last_assistant_message": "edgefocus old phase decision"}
        with patch("time.time", return_value=self.now - 39 * DAY), self.r.transaction():
            event, _ = self.r._event(self.p, self.conversation, "Stop", payload,
                task_id=self.task["id"], task_revision=self.task["revision"], outcome="reported")
            record = self.r._work_capture_event(self.p, event["id"], self.workspace, raw=payload)

        def lookup(task, agent_id=None):
            items = self.r.work_context_items(self.p, self.conversation, query="edgefocus",
                workspace=self.workspace, task_state=task, agent_id=agent_id)
            return [item["memory_id"] for item in items]

        self.assertEqual(lookup(dict(self.task, write_version=self.task["write_version"] + 1)), [record["memory_id"]])
        self.assertEqual(lookup(None), [])
        self.assertEqual(lookup(dict(self.task, revision=self.task["revision"] + 1)), [])
        self.assertEqual(lookup(dict(self.task, assignment_id="different")), [])
        self.assertEqual(lookup(self.task, agent_id="separate-worker"), [])

    def test_precise_lookup_keeps_one_readable_pointer_without_old_conclusions(self):
        self.record("结论：E7712 旧结论要求重置整个项目。", 42 * DAY)
        target = self.record("结论：E7712 旧结论要求直接回滚。" + "应当保留历史记录。" * 10)
        card, = self.recall("E7712")
        self.assertEqual(card["memory_id"], target)
        self.assertEqual(card["reference_status"], "historical")
        self.assertTrue(card["read_required"])
        self.assertEqual(card["validation_level"], "reported")
        self.assertNotIn("summary", card)
        self.assertNotIn("旧结论", card["title"])
        self.assertEqual(self.recall("E7712"), [])
        self.assertIn("旧结论", json.dumps(self.r.work_read(self.p, target, expected_revision=1,
                                                        workspace=self.workspace), ensure_ascii=False))

    def test_exact_file_history_keeps_path_and_later_file_warning(self):
        source = self.record("edgefocus obsolete plan", paths=("alpha.py",))
        raw = {"tool_name": "Read", "tool_input": {"file_path": "alpha.py"}}
        card, = self.recall(tool_only=True, raw=raw)
        self.assertEqual(card["memory_id"], source)
        self.assertEqual(card["files"][0]["path"], "alpha.py")
        self.assertNotIn("obsolete", str(card))
        self.assertNotIn("summary", card)
        self.change("alpha.py", "current version of this file")
        warning, = self.recall(tool_only=True, raw=raw)
        self.assertEqual(warning["reference_role"], "source_update")
        self.assertTrue(warning["file_version_changed"])

    def test_older_user_constraints_remain_eligible(self):
        source = self.record("edgefocus must preserve revision ordering", kind="UserPromptSubmit")
        card, = self.recall()
        self.assertEqual(card["memory_id"], source)
        self.assertIn("must preserve", card["summary"])

    def test_old_pointer_cannot_displace_the_only_handoff_slot(self):
        self.r.config["work_memory"]["max_items"] = 1
        self.record("E7712 obsolete decision")
        payload = {"last_assistant_message": "continue verifying the ledger after compaction"}
        with patch("time.time", return_value=self.now - 10), self.r.transaction():
            event, _ = self.r._event(self.p, self.conversation, "Stop", payload,
                task_id=self.task["id"], task_revision=self.task["revision"], outcome="reported")
            self.r._work_capture_event(self.p, event["id"], self.workspace, raw=payload)
        card, = self.recall("E7712", compact=True)
        self.assertEqual(card.get("reference_role"), "task_handoff")
        self.assertIn("verifying the ledger", card["summary"])

    def test_multi_file_lookup_shares_one_background_slot(self):
        self.record("alpha obsolete decision", paths=("alpha.py",))
        self.record("beta obsolete decision", paths=("beta.py",))
        raw = {"tool_name": "apply_patch", "tool_input": {"patch":
               "*** Begin Patch\n*** Update File: alpha.py\n*** Update File: beta.py\n*** End Patch"}}
        cards = self.recall(tool_only=True, raw=raw)
        self.assertEqual(len(cards), 1)
        self.assertNotIn("obsolete", str(cards))
        self.assertTrue(cards[0]["read_required"])

    def test_old_same_task_handoff_survives_compaction(self):
        payload = {"last_assistant_message": "edgefocus retain the pending handoff"}
        with patch("time.time", return_value=self.now - 39 * DAY), self.r.transaction():
            event, _ = self.r._event(self.p, self.conversation, "Stop", payload,
                task_id=self.task["id"], task_revision=self.task["revision"], outcome="reported")
            self.r._work_capture_event(self.p, event["id"], self.workspace, raw=payload)
        card, = self.recall(compact=True)
        self.assertEqual(card["reference_role"], "task_handoff")
        self.assertIn("pending handoff", card["summary"])
