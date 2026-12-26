"""Passive checkout warnings must never stand in for a file or a source receipt."""
import json
import unittest
from unittest.mock import patch

from agent_learning.mcp import Server
from agent_learning.runtime import Runtime
from agent_learning.work_notice_delivery import FileNoticeGate
from tests import test_work_notice_focus as fixtures


class SummaryGapTests(unittest.TestCase):
    setUp = fixtures.WorkNoticeFocusTests.setUp
    context = fixtures.WorkNoticeFocusTests.context
    cards = staticmethod(fixtures.WorkNoticeFocusTests.cards)
    change = fixtures.WorkNoticeFocusTests.change
    item = fixtures.WorkNoticeFocusTests.item
    new_task = fixtures.WorkNoticeFocusTests.new_task

    def seed(self, count=7, *, switch=True, method="hook"):
        self.r.config["work_memory"].update(max_context_chars=600, max_items=3)
        self.sources = {}
        for i in range(count):
            name = f"archive{i}.py"
            self.change(name, "original")
            raw = {"tool_name": "apply_patch", "tool_input": "*** Begin Patch\n" +
                   f"*** Update File: {name}\n*** Update File: beta.py\n*** End Patch",
                   "tool_response": {"exit_code": 0, "output": "edits completed"}}
            with self.r.transaction():
                event, _ = self.r._event(self.p, self.conversation, "PostToolUse", raw,
                    task_id=self.task["id"], task_revision=self.task["revision"], outcome="succeeded")
                self.r._work_capture_event(self.p, event["id"], self.workspace, raw=raw)
            summary = self.r.record_work_summary(self.p, f"review-{i}", {
                "title": f"Previous review {i}", "summary": "Checked the old implementation."},
                [self.r.work_source_snapshot(self.p, event["id"])], self.conversation,
                self.task["id"], self.task["revision"])
            self.r.work_record_exposure(self.p, self.conversation, [self.item(summary)], method=method,
                                       task_state=self.task, workspace=self.workspace)
            mid = summary["memory_id"]
            self.sources[mid] = name, event["id"]
            primary, states = self.r.db.execute("SELECT primary_checkout,file_states FROM work_file_check_schedule "
                                                "WHERE memory_id=?", (mid,)).fetchone()
            states = json.loads(states)
            fp = states.pop(primary + ":" + name)["fingerprint"]
            states["legacy:" + name] = {"status": "unknown", "fingerprint": fp}
            self.r.db.execute("UPDATE work_file_check_schedule SET file_states=? WHERE memory_id=?",
                              (json.dumps(states), mid))
        if switch:
            self.new_task()

    def gaps(self, **kwargs):
        return [c for c in self.context(**kwargs) if c.get("source_files_unverified")
                and not c.get("files") and c["memory_id"] in self.sources]

    def receipts(self):
        return {r[0] for r in self.r.db.execute("SELECT memory_id FROM work_file_check_schedule "
                "WHERE uncertainty_token LIKE 'identity:%'")}

    def test_continue_and_task_revision_do_not_drain_old_summaries(self):
        self.seed()
        first, = self.gaps()
        shown = {member["memory_id"] for member in [first, *first.get("related_memories", [])]}
        self.assertGreater(len(shown), 1)
        self.assertEqual(self.receipts(), shown)
        self.assertEqual(self.gaps(), [])
        self.r.task_update(self.p, self.conversation, "investigate a different module")
        self.assertEqual(self.gaps(query="继续推进"), [])
        self.assertEqual(self.gaps(query="continue", compact=True), [])
        self.assertEqual(self.receipts(), shown)
        mid = next(iter(self.sources.keys() - shown))
        name, _ = self.sources[mid]
        self.assertEqual(self.gaps(query="other-" + name), [])
        self.assertIn(mid, {c["memory_id"] for c in self.gaps(path=name)})
        self.assertIn(mid, self.receipts())

    def test_shared_warning_waits_for_budget_and_never_hides_real_changes(self):
        self.seed(4)
        self.r.config["work_memory"]["max_context_chars"] = 128
        self.assertEqual(self.gaps(), [])
        self.assertEqual(self.receipts(), set())
        self.r.config["work_memory"]["max_context_chars"] = 1800
        self.assertEqual(len(self.gaps()), 1)
        hidden = next(iter(self.sources.keys() - self.receipts()))
        self.change("beta.py", "changed after the reminder")
        for _ in range(5):
            if any(c["memory_id"] == hidden and c.get("file_version_changed") for c in self.context()):
                break
        else:
            self.fail("a known file changed on an undisplayed summary")

    def test_individual_warnings_survive_for_manual_exposures(self):
        self.seed(5, method="mcp")
        for _ in range(6):
            self.gaps()
        self.assertEqual(self.receipts(), self.sources.keys())

    def test_individual_warnings_survive_for_current_task(self):
        self.seed(5, switch=False)
        for _ in range(6):
            self.gaps()
        self.assertEqual(self.receipts(), self.sources.keys())

    def test_manual_read_and_changed_source_are_independent_of_shared_wording(self):
        self.seed()
        self.assertEqual(len(self.gaps()), 1)
        pending = sorted(self.sources.keys() - self.receipts())
        server = Server(self.r, self.p, context_handle=self.handle, workspace=self.workspace)
        self.addCleanup(server.close)
        result = server.call("work_memory_read", {"memory_id": pending[0]})
        self.assertIn("content", result)
        self.assertFalse(result.get("already_read"))
        self.assertIn(self.sources[pending[0]][0], {f["relative_path"] for f in result["files"]})
        mid = pending[1]
        self.r.db.execute("UPDATE events SET payload=? WHERE id=?",
                          (json.dumps({"tool_response": "correction"}), self.sources[mid][1]))
        changes = {c["memory_id"]: c for c in self.context()}
        self.assertTrue(changes[mid]["source_changed"])
        self.assertNotIn("summary", changes[mid])

    def test_failed_exposure_does_not_silence_pending_records(self):
        self.seed()
        self.r.db.execute("""CREATE TEMP TRIGGER reject_receipt BEFORE INSERT ON work_file_check_schedule
                            BEGIN SELECT RAISE(ABORT, 'synthetic write error'); END""")
        self.assertTrue(self.gaps())
        self.assertEqual(self.receipts(), set())
        self.r.db.execute("DROP TRIGGER reject_receipt")
        self.assertTrue(self.gaps())
        self.assertEqual(self.gaps(), [])

    def test_corrupt_gap_receipt_and_explicit_filename_still_surface(self):
        self.seed()
        self.assertEqual(len(self.gaps()), 1)
        broken, focused = sorted(self.sources.keys() - self.receipts())[:2]
        self.r.db.execute("UPDATE work_file_check_schedule SET uncertainty_token='identity:v2:damaged' "
                          "WHERE memory_id=?", (broken,))
        self.assertEqual([c["memory_id"] for c in self.gaps()], [broken])
        self.assertEqual(self.gaps(), [])
        query = "检查 " + self.sources[focused][0] + " 的改动"
        self.assertEqual([c["memory_id"] for c in self.gaps(query=query)], [focused])
        self.assertEqual(self.gaps(query=query), [])

    def test_concurrent_delivery_is_rechecked_before_rendering(self):
        self.seed()
        validate = self.r.work_validate_items

        def after_recall(*args, **kwargs):
            gate = FileNoticeGate(self.r, self.p, self.conversation, None, "other-task", "persistent",
                                  workspace=self.workspace)
            gate.record_summary_gap()
            return validate(*args, **kwargs)

        with patch.object(self.r, "work_validate_items", side_effect=after_recall):
            self.assertEqual(self.gaps(), [])
        self.assertEqual(self.receipts(), set())

    def test_session_warning_is_local_to_checkout_host_and_generation(self):
        def gate(runtime, conversation, *, agent=None, delivery="persistent", workspace=None):
            return FileNoticeGate(runtime, self.p, conversation, agent, "task", delivery,
                                  workspace=workspace or self.workspace)

        for host, table in (("codex", None), ("dsh", "dsh_sessions"),
                            ("antigravity", "antigravity_trajectories")):
            with self.subTest(host=host):
                r = Runtime(self.root / "home", host=host, config={})
                self.addCleanup(r.close)
                conversation = r.host_conversation("reader")
                if table:
                    gate(r, conversation).record_summary_gap()
                    self.assertFalse(gate(r, conversation).summary_gap_shown())
                    r.db.execute(f"INSERT INTO {table}(project,conversation) VALUES(?,?)", (self.p, conversation))
                gate(r, conversation).record_summary_gap()
                self.assertTrue(gate(r, conversation).summary_gap_shown())
                self.assertFalse(gate(r, conversation, workspace=self.root).summary_gap_shown())
                self.assertFalse(gate(r, conversation, delivery="ephemeral").summary_gap_shown())
                self.assertFalse(gate(r, conversation, agent="child").summary_gap_shown())
                self.assertFalse(gate(r, r.host_conversation("other")).summary_gap_shown())
                if table:
                    r.db.execute(f"UPDATE {table} SET ambiguous=1 WHERE conversation=?", (conversation,))
                    self.assertFalse(gate(r, conversation).summary_gap_shown())
                    r.db.execute(f"UPDATE {table} SET ambiguous=0,generation=2 WHERE conversation=?", (conversation,))
                    self.assertFalse(gate(r, conversation).summary_gap_shown())
