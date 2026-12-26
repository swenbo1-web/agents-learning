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

    def seed(self, count=7, *, switch=True, method="hook", shared="beta.py"):
        self.r.config["work_memory"].update(max_context_chars=600, max_items=3)
        self.sources = {}
        for i in range(count):
            name = f"archive{i}.py"
            self.change(name, "original")
            raw = {"tool_name": "apply_patch", "tool_input": "*** Begin Patch\n" +
                   f"*** Update File: {name}\n*** Update File: {shared}\n*** End Patch",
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

    def test_same_visible_change_shares_one_warning_per_version_with_independent_legacy_gaps(self):
        target = "ControllerForLocalAndRemotePlayerInputs.py"
        self.change(target, "original")
        self.seed(3, shared=target)

        def states():
            return {mid: json.loads(raw) for mid, raw in self.r.db.execute(
                "SELECT memory_id,file_states FROM work_file_check_schedule")}

        before = states()
        versions = []
        for seconds in (0, 240):
            self.change(target, "changed " + str(seconds))
            card, = self.context(seconds=seconds, path=target)
            shown = [member["memory_id"] for member in [card, *card.get("related_memories", [])]]
            self.assertCountEqual(shown, self.sources)
            self.assertEqual([file["path"] for file in card["files"]], [target])
            self.assertTrue(card["source_files_unverified"] and card["file_version_changed"] and card["read_required"])
            chars, raw = self.r.db.execute("SELECT output_chars,cards FROM context_output_observations "
                                          "ORDER BY rowid DESC LIMIT 1").fetchone()
            self.assertLessEqual(chars, 600)
            notice, = json.loads(raw)
            self.assertEqual((notice["member_count"], notice["file_warning"]), (3, "identity_missing"))
            self.assertNotIn(target, raw)
            versions.append(notice["file_state_digest"])
            after = states()
            for mid in shown:
                unknown = "legacy:" + self.sources[mid][0]
                self.assertEqual(after[mid][unknown], before[mid][unknown])
                self.assertNotEqual(after[mid], before[mid])
            before = after
            self.assertEqual(self.receipts(), set(shown))
            for offset in (14, 29):
                self.assertFalse(self.context(seconds + offset, path=target))
            self.assertEqual(states(), after)
            self.assertFalse(any(c.get("file_state_changed") for c in self.context(seconds + 31)))
        self.assertNotEqual(*versions)

    def test_mixed_warning_does_not_cover_an_explicit_request_for_the_unknown_file(self):
        self.seed(1)
        self.change("beta.py", "changed")
        warning, = self.context(path="beta.py")
        self.assertTrue(warning["source_files_unverified"])
        # The tool's own observation is separate evidence, not a replay
        # of the earlier model-reported summary.
        again = self.context(10, path="beta.py")
        self.assertFalse(any(c["memory_id"] == warning["memory_id"] for c in again))
        self.assertTrue(any(c["validation_level"] == "tool_observed" for c in again))
        explicit, = self.context(15, path="archive0.py")
        self.assertEqual(explicit["memory_id"], warning["memory_id"])
        self.assertIn("archive0.py", [f["path"] for f in explicit["files"]])

    def test_changed_unresolved_companion_is_not_silenced_by_a_known_file_receipt(self):
        self.seed(1)
        self.change("beta.py", "changed")
        warning, = self.context(path="beta.py")
        self.change("archive0.py", "new contents")
        refreshed, = self.context(10, path="beta.py")
        self.assertEqual(refreshed["memory_id"], warning["memory_id"])
        self.assertIn("archive0.py", [f["path"] for f in refreshed["files"]])

    def test_mixed_transition_never_acknowledges_a_member_omitted_by_budget(self):
        self.seed(3)
        self.r.config["work_memory"]["max_context_chars"] = 430
        self.change("beta.py", "new contents")
        first, = self.context()
        self.assertEqual(first["files"][0]["path"], "beta.py")
        self.assertNotIn("related_memories", first)
        self.assertEqual(self.receipts(), {first["memory_id"]})
        self.r.config["work_memory"]["max_context_chars"] = 600
        second, = self.context(2)
        self.assertCountEqual([m["memory_id"] for m in [second, *second["related_memories"]]],
                              self.sources.keys() - {first["memory_id"]})
        self.assertFalse(self.context(35))

    def test_same_path_changed_during_revalidation_keeps_distinct_versions(self):
        self.seed(2)
        self.r.config["work_memory"]["max_context_chars"] = 1800
        self.change("beta.py", "first")
        validate = self.r.work_validate_items

        def split_versions(project, items, *args, **kwargs):
            self.assertEqual(len(items), 2)
            first = validate(project, items[:1], *args, **kwargs)
            self.change("beta.py", "second longer version")
            return first + validate(project, items[1:], *args, **kwargs)

        with patch.object(self.r, "work_validate_items", side_effect=split_versions):
            first, second = self.context()
        self.assertCountEqual([first["memory_id"], second["memory_id"]], self.sources)
        self.assertEqual(first["files"], second["files"])
        self.assertFalse(any("related_memories" in c for c in (first, second)))
        # Only the earlier record should still need the second version.
        pending, = self.context(31)
        self.assertEqual(pending["memory_id"], first["memory_id"])

    def test_changed_source_stays_independent_of_mixed_file_warnings(self):
        self.seed(3)
        self.r.config["work_memory"]["max_context_chars"] = 1800
        risk = next(iter(self.sources))
        self.r.db.execute("UPDATE events SET payload=? WHERE id=?",
                          (json.dumps({"tool_response": "correction"}), self.sources[risk][1]))
        self.change("beta.py", "new contents")
        changes = self.context()
        changed, = [card for card in changes if card.get("source_changed")]
        self.assertEqual(changed["memory_id"], risk)
        self.assertNotIn("related_memories", changed)
        shared, = [card for card in changes if not card.get("source_changed")]
        self.assertCountEqual([m["memory_id"] for m in [shared, *shared["related_memories"]]],
                              self.sources.keys() - {risk})

    def test_ephemeral_input_never_uses_mixed_summary_grouping(self):
        self.seed(3)
        self.r.config["work_memory"]["max_context_chars"] = 1800
        self.change("beta.py", "new contents")
        changes = self.context(delivery="ephemeral")
        self.assertCountEqual([card["memory_id"] for card in changes], self.sources)
        self.assertFalse(any("related_memories" in card for card in changes))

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
