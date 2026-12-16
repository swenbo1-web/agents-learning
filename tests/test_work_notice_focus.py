"""Only newly displayed facts can advance an old file observation."""
import json
import unittest
from unittest.mock import patch

from agent_learning.runtime import encode
from tests import test_work_notice_edges1445 as fixtures


class WorkNoticeFocusTests(unittest.TestCase):
    setUp = fixtures.WorkNoticeEdgeTests.setUp
    change = fixtures.WorkNoticeEdgeTests.change
    restore = fixtures.WorkNoticeEdgeTests.restore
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

    def old_summary(self, *, failed_step=False):
        self.r.config["work_memory"]["max_context_chars"] = 420
        raw = {"tool_name": "apply_patch", "tool_input": "*** Begin Patch\n" +
               "".join("*** Update File: " + path + "\n" for path in self.original) + "*** End Patch",
               "tool_response": {"exit_code": 0, "output": "ledger edit completed"}}
        sources = []
        with self.r.transaction():
            if failed_step:
                payload = {"tool_name": "Bash", "tool_input": {"command": "ledger-check"},
                           "tool_response": {"exit_code": 1, "output": "initial check failed"}}
                failed, _ = self.r._event(self.p, "writer", "PostToolUse", payload, outcome="failed")
                self.r._work_capture_event(self.p, failed["id"], self.workspace, raw=payload)
                sources.append(self.r.work_source_snapshot(self.p, failed["id"]))
            event, _ = self.r._event(self.p, "writer", "PostToolUse", raw, outcome="succeeded")
            self.r._work_capture_event(self.p, event["id"], self.workspace, raw=raw)
            sources.append(self.r.work_source_snapshot(self.p, event["id"]))
        source = self.r.record_work_summary(self.p, "old-review", {
            "title": "Ledger review", "summary": "Edited three ledger files."}, sources, "writer")
        self.r.work_record_exposure(self.p, self.conversation, [self.item(source)], method="mcp",
                                    task_state=self.task, workspace=self.workspace)
        return dict(source, event=event)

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

    def test_switching_workspace_keeps_unrelated_history_out_of_continue(self):
        source = self.observed_write("alpha.py")
        baseline = self.exposure(source)
        self.new_task()
        other = self.workspace.parent / "other-checkout"
        other.mkdir()
        with patch.object(self, "workspace", other):
            self.assertEqual(self.context(query="继续推进", tool_only=False), [])
            self.assertEqual(self.context(1, path="other.py"), [])
        self.assertEqual(self.exposure(source), baseline)
        self.change("alpha.py", "updated")
        self.assertTrue(self.context(2, path="alpha.py"))

    def test_same_task_switch_waits_for_actual_file_use_without_acknowledging_a_change(self):
        source = self.observed_write("alpha.py")
        baseline = self.exposure(source)
        other = self.root / "other-checkout"
        other.mkdir()
        with patch.object(self, "workspace", other):
            self.assertEqual(self.context(query="继续推进", tool_only=False), [])
            self.assertEqual(self.context(1, path="unrelated.py"), [])
        self.assertEqual(self.exposure(source), baseline)
        self.assertEqual(self.context(2), [])
        self.change("alpha.py", "actual change")
        changed, = self.context(3)
        self.assertTrue(changed["file_version_changed"])
        with patch.object(self, "workspace", other):
            self.assertEqual(self.context(40, path="unrelated.py"), [])
            named, = self.context(41, query="查看 alpha.py 的版本", tool_only=False)
            self.assertTrue(named["source_files_unverified"])
            self.assertIn("checkout_key", named["files"][0])

    def test_same_task_switch_preserves_manual_or_untrusted_observations(self):
        self.observed_write("alpha.py", method="mcp")
        self.observed_write("beta.py")
        other = self.root / "other-checkout"
        other.mkdir()
        with self.r.transaction():
            self.r.db.execute("UPDATE work_exposures SET task_key='{}' WHERE method='hook'")
        with patch.object(self, "workspace", other):
            cards = self.context(path="unrelated.py")
        self.assertCountEqual([path["path"] for card in cards if card.get("source_files_unverified")
                               for path in card["files"]], ["alpha.py", "beta.py"])

    def test_repeated_verified_write_shrinks_without_losing_version_or_silencing_risks(self):
        source = self.observed_write("alpha.py")
        self.change("alpha.py", "first change")
        initial, = self.context()
        self.assertIn("recheck", initial)
        self.change("alpha.py", "second distinct change")
        shorter, = self.context(31)
        self.assertLess(len(encode(shorter)), len(encode(initial)) - 60)
        self.assertEqual(shorter["files"], [{"path": "alpha.py"}])
        self.assertIn("复核", shorter["title"])
        for key in ("memory_id", "revision", "state", "validation_level", "read_required", "reference_role",
                    "file_version_changed", "file_state_changed"):
            self.assertEqual(shorter[key], initial[key])
        self.assertEqual(shorter["memory_id"], source["memory_id"])
        self.assertEqual(self.context(62), [])
        (self.workspace / "alpha.py").unlink()
        missing, = self.context(63)
        self.assertTrue(missing["source_files_unverified"])
        self.assertIn("recheck", missing)
        self.restore("alpha.py")
        recovered, = self.context(64)
        self.assertIn("recheck", recovered)
        self.assertFalse(recovered.get("file_version_changed"))
        self.change("alpha.py", "new change after restoration")
        self.assertIn("recheck", self.context(95)[0])

    def test_prior_version_cannot_shorten_first_notice_in_new_context(self):
        self.observed_write("alpha.py")
        self.change("alpha.py", "first change")
        self.context()
        self.change("alpha.py", "new change after compact")
        card, = self.context(31, compact=True, tool_only=False)
        self.assertTrue(card["file_version_changed"])
        self.assertIn("recheck", card)

    def test_visible_file_recheck_after_compact_shortens_only_the_next_real_change(self):
        source = self.observed_write("alpha.py")
        self.change("alpha.py", "first revision")
        first, = self.context()
        self.assertEqual(self.context(31, compact=True, tool_only=False), [])
        index, = self.context(32, path="alpha.py")
        self.assertEqual(index["reference_status"], "file_recheck")
        self.assertEqual(index["files"][0]["path"], "alpha.py")
        self.assertEqual(self.context(33, path="alpha.py"), [])
        self.change("alpha.py", "new revision after the file recheck")
        changed, = self.context(34)
        self.assertEqual(changed["memory_id"], source["memory_id"])
        self.assertEqual(changed["files"], [{"path": "alpha.py"}])
        self.assertIn("复核", changed["title"])
        self.assertLess(len(encode(changed)), len(encode(first)) - 60)
        for field in ("state", "validation_level", "reference_role", "file_version_changed",
                      "file_state_changed", "read_required"):
            self.assertEqual(changed[field], first[field])
        self.assertEqual(self.context(65), [])
        (self.workspace / "alpha.py").unlink()
        missing, = self.context(66)
        self.assertTrue(missing["source_files_unverified"])
        self.assertIn("recheck", missing)

    def test_hidden_file_recheck_cannot_shorten_the_next_notice(self):
        self.observed_write("alpha.py")
        self.change("alpha.py", "first revision")
        self.context()
        self.context(31, compact=True, tool_only=False)
        with patch.dict(self.r.config["work_memory"], max_context_chars=128):
            self.assertEqual(self.context(32, path="alpha.py"), [])
        self.change("alpha.py", "different revision after hidden recheck")
        self.assertIn("recheck", self.context(33)[0])

    def test_recheck_familiarity_ends_at_the_next_compaction(self):
        self.observed_write("alpha.py")
        self.change("alpha.py", "first revision")
        self.context()
        self.context(31, compact=True, tool_only=False)
        index, = self.context(32, path="alpha.py")
        self.assertEqual(index["reference_status"], "file_recheck")
        self.context(33, compact=True, tool_only=False)
        self.change("alpha.py", "new revision in another compacted context")
        notice, = self.context(64)
        self.assertIn("recheck", notice)
        self.assertTrue(notice["file_version_changed"])

    def test_grouped_repeated_writes_keep_all_source_ids_and_manual_boundaries(self):
        first = self.observed_write("alpha.py")
        self.change("alpha.py", "first edit")
        self.assertIn("recheck", self.context()[0])
        second = self.observed_write("alpha.py")
        self.change("alpha.py", "another edit")
        card, = self.context(31)
        self.assertEqual(card["files"], [{"path": "alpha.py"}])
        self.assertCountEqual([c["memory_id"] for c in (card, *card["related_memories"])],
                              [first["memory_id"], second["memory_id"]])
        self.assertEqual(self.exposure(first), self.exposure(second))
        self.assertEqual(self.context(62), [])
        self.observed_write("alpha.py", method="mcp")
        self.change("alpha.py", "third distinct edit")
        full, = self.context(93)
        self.assertIn("recheck", full)
        self.assertEqual(full["files"][0]["relation"], "write_target")

    def test_foreign_checkout_does_not_make_old_edits_current(self):
        from agent_learning.work_memory import _unrelated_prior_notice
        row = {"task_id": "old", "shown_task": '{"id":"current"}', "shown_method": "mcp"}
        file = {"checkout_key": "other", "relative_path": "docs/report.md",
                "current_version": {"status": "outside_workspace"}}
        item = {"type": "file_change", "state": "unknown", "validation_level": "tool_observed",
                "files": [file], "file_observation": {"reason": "file_state_unverified",
                "total_count": 1, "checked_count": 1}}
        def deferred(query="继续推进", **extra):
            return _unrelated_prior_notice(row, dict(item, **extra), "current", (), query)
        self.assertTrue(deferred())
        self.assertFalse(deferred("核对 report.md"))
        self.assertFalse(deferred(source_changed=True))
        self.assertFalse(deferred(pending_counterexample_count=1))
        file["current_version"]["status"] = "unavailable"
        self.assertFalse(deferred())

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

    def test_pathless_summary_warning_waits_for_relevant_work_after_task_switch(self):
        source = self.old_summary()
        baseline = self.exposure(source)
        (self.workspace / "alpha.py").unlink()
        warning, = self.context()
        self.assertTrue(warning["source_files_unverified"])
        self.assertNotIn("files", warning)
        self.assertEqual(self.context(1, compact=True), [warning])
        self.new_task()
        self.assertEqual(self.context(2, path="unrelated.py"), [])
        self.assertEqual(self.context(3, query="继续推进", tool_only=False), [])
        self.assertEqual(self.context(4, compact=True), [])
        self.assertEqual(self.exposure(source), baseline)
        self.assertEqual(self.context(5, path="alpha.py"), [warning])
        self.new_task()
        self.assertEqual(self.context(6, query="Check alpha.py.", tool_only=False), [warning])

    def test_summary_uncertainty_rechecks_new_risks_and_never_acknowledges_hidden_files(self):
        source = self.old_summary()
        baseline = self.exposure(source)
        (self.workspace / "alpha.py").unlink()
        self.r.config["work_memory"]["max_context_chars"] = 128
        self.assertEqual(self.context(), [])
        self.new_task()
        self.r.config["work_memory"]["max_context_chars"] = 420
        warning, = self.context(1)
        self.new_task()
        self.assertEqual(self.context(2), [])
        (self.workspace / "beta.py").unlink()
        self.assertEqual(self.context(3), [warning])
        self.assertEqual(self.exposure(source), baseline)
        self.new_task()
        self.assertEqual(self.context(4), [])
        self.r.db.execute("UPDATE events SET payload=? WHERE id=?",
            (encode({"tool_response": "revised source"}), source["event"]["id"]))
        changed, = self.context(5)
        self.assertTrue(changed["source_changed"])
        self.assertNotIn("summary", changed)
        self.assertNotIn("revised source", str(changed))
        self.assertFalse(any(item.get("source_changed") for item in self.context(6)))

    def test_expanding_a_pathless_warning_does_not_restart_its_automatic_cycle(self):
        from agent_learning.mcp import Server
        source = self.old_summary()
        (self.workspace / "alpha.py").unlink()
        warning, = self.context()
        self.assertNotIn("files", warning)
        server = Server(self.r, self.p, workspace=self.workspace)
        result = server.call("work_memory_read", {
            "memory_id": source["memory_id"], "context_handle": self.handle})
        self.assertEqual(result["memory_id"], source["memory_id"])
        self.new_task()
        self.assertEqual(self.context(1, path="geometry.py"), [])
        targeted, = self.context(2, path="alpha.py")
        self.assertEqual(targeted["memory_id"], warning["memory_id"])
        self.assertTrue(targeted["source_files_unverified"])
        self.assertTrue(targeted["read_required"])

    def test_restoration_allows_a_fresh_warning_even_when_summary_has_an_old_failure(self):
        self.old_summary(failed_step=True)
        (self.workspace / "alpha.py").unlink()
        warning, = self.context()
        self.new_task()
        self.assertEqual(self.context(1), [])
        self.restore("alpha.py")
        self.assertEqual(self.context(2), [])
        (self.workspace / "alpha.py").unlink()
        self.assertEqual(self.context(3), [warning])


if __name__ == "__main__":
    unittest.main()
