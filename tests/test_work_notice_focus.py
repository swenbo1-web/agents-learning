"""Only newly displayed facts can advance an old file observation."""
import json
import unittest
from unittest.mock import patch

from agent_learning.runtime import encode
from tests import test_work_notice_edges1445 as fixtures


class WorkNoticeFocusTests(unittest.TestCase):
    setUp = fixtures.WorkNoticeEdgeTests.setUp
    change = fixtures.WorkNoticeEdgeTests.change
    item = fixtures.WorkNoticeEdgeTests.item
    cards = staticmethod(fixtures.WorkNoticeEdgeTests.cards)

    def observed_write(self, *paths, method="hook"):
        self.sequence += 1
        payload = {"tool_name": "apply_patch", "tool_input": {"patch": "*** Begin Patch\n" +
            "".join("*** Update File: " + path + "\n" for path in paths) + "*** End Patch"},
            "tool_response": {"output": "previous ledger operation %d" % self.sequence}}
        with self.r.transaction():
            event, _ = self.r._event(self.p, self.conversation, "PostToolUse", payload,
                task_id=self.task["id"], task_revision=self.task["revision"], outcome="unknown")
            memory = self.r._work_capture_event(self.p, event["id"], self.workspace, raw=payload)
        source = {"memory_id": memory["memory_id"], "event": event}
        self.r.work_record_exposure(self.p, self.conversation, [self.item(source)], method=method,
                                    task_state=self.task, workspace=self.workspace)
        return source

    def exposure(self, source):
        return json.loads(self.r.db.execute("SELECT file_state FROM work_exposures WHERE memory_id=?",
                                           (source["memory_id"],)).fetchone()[0])

    def context(self, seconds=0, path=None, query="geometry", tool_only=True, **options):
        raw = {"tool_name": "Read", "tool_input": {"file_path": path}} if path else None
        with patch("agent_learning.work_notice_delivery.time.time", return_value=self.now + seconds):
            text = self.r._context(self.p, self.conversation, query=query, context_handle=self.handle,
                workspace=self.workspace, tool_only=tool_only, raw=raw, **options)
        return self.cards(text)

    def new_task(self):
        self.task = self.r.task_update(self.p, self.conversation, "geometry curve review", new_task=True,
            expected_task_id=self.task["id"], expected_write_version=self.task["write_version"])

    def test_overlap_is_sent_once_and_only_visible_paths_advance_each_id(self):
        sources = [self.observed_write("alpha.py", other) for other in ("beta.py", "gamma.py")]
        before = {source["memory_id"]: self.exposure(source) for source in sources}
        for path in self.original:
            self.change(path, "a new revision of " + path)
        cards = self.context()
        self.assertEqual(len(cards), 2)
        self.assertCountEqual([file["path"] for card in cards for file in card["files"]], self.original)
        for source in sources:
            card = next(card for card in cards if card["memory_id"] == source["memory_id"])
            self.assertEqual((card["state"], card["validation_level"], card["read_required"]),
                             ("unknown", "tool_observed", True))
            changed = {k for k, v in self.exposure(source).items() if v != before[source["memory_id"]][k]}
            self.assertEqual(changed, {file["path"] for file in card["files"]})
        self.assertEqual(self.context(31), [])
        self.change("alpha.py", "another revision that must remain visible")
        self.assertEqual([f["path"] for card in self.context(62) for f in card["files"]], ["alpha.py"])

    def test_overlap_across_callbacks_does_not_block_another_path_or_fake_its_delivery(self):
        self.r.config["work_memory"]["max_items"] = 1
        sources = [self.observed_write("alpha.py", other) for other in ("beta.py", "gamma.py")]
        for path in self.original:
            self.change(path, "different " + path)
        first, = self.context()
        other = next(source for source in sources if source["memory_id"] != first["memory_id"])
        before = self.exposure(other)
        self.r.config["work_memory"]["max_context_chars"] = 128
        self.assertEqual(self.context(31), [])
        self.assertEqual(self.exposure(other), before)
        self.r.config["work_memory"]["max_context_chars"] = 600
        second, = self.context(62)
        self.assertEqual(second["memory_id"], other["memory_id"])
        self.assertCountEqual([f["path"] for f in first["files"] + second["files"]], self.original)
        self.assertEqual(self.exposure(other)["alpha.py"], before["alpha.py"])

    def test_unrelated_old_write_stays_pending_for_an_explicit_target(self):
        source = self.observed_write("alpha.py", "beta.py")
        before = self.exposure(source)
        self.new_task()
        self.change("alpha.py", "different ledger implementation")
        self.assertEqual(self.context(path="gamma.py"), [])
        self.assertEqual(self.context(31, query="继续推进", tool_only=False), [])
        self.assertEqual(self.exposure(source), before)
        self.assertEqual(self.r.work_search(self.p, file_path="alpha.py",
            workspace=self.workspace)["items"][0]["memory_id"], source["memory_id"])
        card, = self.context(62, path="alpha.py")
        self.assertEqual(card["memory_id"], source["memory_id"])
        self.assertTrue(card["file_version_changed"])
        self.change("alpha.py", "now the current task has seen this source")
        self.assertTrue(self.context(93, path="gamma.py")[0]["file_version_changed"])

    def test_old_progress_document_does_not_pull_in_unrelated_edits(self):
        self.change("progress.md", "old progress")
        sources = {name: self.observed_write("progress.md", name) for name in self.original}
        self.new_task()
        self.r.config["work_memory"]["max_context_chars"] = 600
        for name in (*self.original, "progress.md"):
            self.change(name, "current state of " + name)
        self.assertEqual(self.context(query="继续推进", tool_only=False), [])
        self.assertEqual(self.context(31, path="curve.py"), [])
        first, = self.context(62, query="Check beta.py.", tool_only=False)
        self.assertEqual(first["memory_id"], sources["beta.py"]["memory_id"])
        self.assertCountEqual([file["path"] for file in first["files"]], ["progress.md", "beta.py"])
        second, = self.context(93, path="gamma.py")
        self.assertEqual(second["memory_id"], sources["gamma.py"]["memory_id"])
        self.assertEqual([file["path"] for file in second["files"]], ["gamma.py"])
        self.assertEqual(self.context(124, path="curve.py"), [])

    def test_topic_match_still_selects_an_old_write_without_an_explicit_filename(self):
        source = self.observed_write("alpha.py")
        self.new_task()
        self.change("alpha.py", "updated ledger operation")
        card, = self.context(query="ledger operation", tool_only=False)
        self.assertEqual(card["memory_id"], source["memory_id"])
        self.assertTrue(card["file_state_changed"])

    def test_three_covered_paths_do_not_starve_a_fourth_observed_path(self):
        self.change("z.py", "old fourth file")
        multi = self.observed_write(*self.original, "z.py")
        selected = self.r.work_search(self.p, file_path="z.py", workspace=self.workspace)["items"]
        self.r.work_record_exposure(self.p, self.conversation, selected, method="mcp", task_state=self.task,
                                    workspace=self.workspace)
        before = self.exposure(multi)
        self.assertEqual(len(before), 4)
        for name in self.original:
            self.observed_write(name)
        self.r.db.execute("UPDATE work_exposures SET created=1 WHERE memory_id=?", (multi["memory_id"],))
        for name in before:
            self.change(name, "new state of " + name)
        self.assertCountEqual([f["path"] for card in self.context() for f in card["files"]], self.original)
        self.assertEqual(self.exposure(multi), before)
        fourth, = self.context(31)
        self.assertEqual([f["path"] for f in fourth["files"]], ["z.py"])
        self.assertEqual({k for k, v in self.exposure(multi).items() if v != before[k]}, {"z.py"})

    def test_compaction_rechecks_a_pending_fact_from_another_memory(self):
        for name in ("beta.py", "gamma.py"):
            self.observed_write("alpha.py", name)
        for name in self.original:
            self.change(name, "new state of " + name)
        _, second = self.context()
        self.assertEqual(len(second["files"]), 1)
        self.assertEqual(self.context(31), [])
        recovered, = self.context(62, tool_only=False, compact=True)
        self.assertEqual(recovered["memory_id"], second["memory_id"])
        self.assertEqual([f["path"] for f in recovered["files"]], ["alpha.py"])

    def test_explicit_filename_and_manual_read_remain_eligible_after_a_task_switch(self):
        manual = self.observed_write("alpha.py", method="mcp")
        explicit = self.observed_write("beta.py")
        self.new_task()
        self.change("alpha.py", "manual read changed")
        self.change("beta.py", "target changed")
        cards = self.context(query="check beta.py", tool_only=False)
        self.assertEqual({card["memory_id"] for card in cards}, {manual["memory_id"], explicit["memory_id"]})

    def test_old_task_source_change_and_unavailable_files_are_independent_of_focus(self):
        source = self.observed_write("alpha.py")
        unavailable = self.observed_write("beta.py")
        self.new_task()
        self.change("alpha.py", "different ledger implementation")
        self.r.db.execute("UPDATE events SET payload=? WHERE id=?",
            (encode({"tool_response": "revised source"}), source["event"]["id"]))
        (self.workspace / "beta.py").unlink()
        cards = {card["memory_id"]: card for card in self.context(path="gamma.py")}
        self.assertTrue(cards[source["memory_id"]]["source_changed"])
        self.assertTrue(cards[unavailable["memory_id"]]["source_files_unverified"])


if __name__ == "__main__":
    unittest.main()
