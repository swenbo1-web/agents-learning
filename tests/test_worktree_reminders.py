"""Real WAL snapshots, compaction and checkout boundaries on isolated data."""
import json
import sqlite3
import unittest
from unittest.mock import patch

from agent_learning.runtime import Runtime, encode
from tests import test_work_notice_focus as fixtures


class WorktreeReminderTests(unittest.TestCase):
    setUp = fixtures.WorkNoticeFocusTests.setUp
    change = fixtures.WorkNoticeFocusTests.change
    item = fixtures.WorkNoticeFocusTests.item
    cards = staticmethod(fixtures.WorkNoticeFocusTests.cards)
    context = fixtures.WorkNoticeFocusTests.context
    observed_write = fixtures.WorkNoticeFocusTests.observed_write
    exposure = fixtures.WorkNoticeFocusTests.exposure
    new_task = fixtures.WorkNoticeFocusTests.new_task

    def concurrent_context(self, *args, **kwargs):
        # A second writer commits between loading the delivery baseline and
        # scheduling its next check. No lock injection or fake SQLite errors.
        original = self.r._work_source_item
        writes = []

        def concurrent(*a, **kw):
            result = original(*a, **kw)
            if not writes:
                db = sqlite3.connect(self.root / "home" / "runtime.sqlite3", timeout=0.2)
                try:
                    writes.append(db.execute("UPDATE work_file_check_schedule SET last_checked=last_checked+20").rowcount)
                    db.commit()
                finally:
                    db.close()
            return result

        with patch.object(self.r, "_work_source_item", side_effect=concurrent):
            result = self.context(*args, **kwargs)
        self.assertTrue(writes and writes[0])
        return result

    def test_an_unrelated_writer_cannot_turn_a_checkout_switch_into_repeated_warnings(self):
        source = self.observed_write("alpha.py", "beta.py")
        baseline = self.exposure(source)
        self.new_task()
        self.r.config["work_memory"]["max_context_chars"] = 420
        other = self.root / "other"
        other.mkdir()
        with patch.object(self, "workspace", other):
            self.assertEqual(self.concurrent_context(path="unrelated.py"), [])
            self.assertEqual(self.concurrent_context(1, compact=True), [])
            warning, = self.concurrent_context(2, query="核对 alpha.py", tool_only=False)
            self.assertIn("工作树", warning["title"])
            self.assertTrue(warning["source_files_unverified"])
            self.assertNotIn("files", warning)
            self.assertNotIn("file_version_changed", warning)
            self.assertNotIn("summary", warning)
            last = self.r.db.execute("SELECT cards FROM context_output_observations "
                "WHERE project=? AND conversation=? ORDER BY rowid DESC LIMIT 1", (self.p, self.conversation)).fetchone()
            observed, = json.loads(last[0])
            self.assertEqual(observed["file_warning"], "outside_workspace")
            self.assertNotIn("file_state_digest", observed)
            self.assertEqual(self.concurrent_context(3, query="核对 alpha.py", tool_only=False), [])
            self.assertEqual(self.concurrent_context(4, path="other.py"), [])
            self.assertEqual(self.concurrent_context(5, compact=True), [])
            self.assertEqual(self.concurrent_context(6, query="核对 alpha.py", tool_only=False), [warning])
        self.assertEqual(self.exposure(source), baseline)
        (self.workspace / "alpha.py").unlink()
        actual, = self.concurrent_context(7, path="unrelated.py")
        self.assertTrue(actual["source_files_unverified"])
        self.assertNotIn("工作树范围外", actual["title"])

    def test_prior_expansion_and_compaction_do_not_reset_a_passive_foreign_warning(self):
        source = self.observed_write("alpha.py", method="mcp")
        self.new_task()
        other = self.root / "other"
        other.mkdir()
        with patch.object(self, "workspace", other):
            self.assertEqual(self.concurrent_context(1, compact=True), [])
            self.r.db.execute("UPDATE events SET payload=? WHERE id=?",
                (encode({"tool_response": "revised source"}), source["event"]["id"]))
            warning, = self.concurrent_context(2, path="unrelated.py")
            self.assertTrue(warning["source_changed"])
            self.assertNotIn("summary", warning)
            self.assertNotIn("工作树范围外", warning["title"])

    def test_topic_recall_and_compact_do_not_resurrect_a_passive_old_checkout(self):
        source = self.observed_write("alpha.py", "beta.py")
        self.new_task()
        baseline = self.exposure(source)
        self.r.config["work_memory"]["max_context_chars"] = 420
        other = self.root / "other"
        other.mkdir()
        with patch.object(self, "workspace", other):
            self.assertEqual(self.context(query="previous ledger operation", tool_only=False), [])
            self.assertEqual(self.context(1, query="previous ledger operation", tool_only=False, compact=True), [])
            first, = self.context(2, query="核对 alpha.py", tool_only=False)
            self.assertIn("工作树范围外", first["title"])
            (other / "package.json").write_text('{"name":"app","version":"2.0.0"}', encoding="utf-8")
            self.assertEqual(self.context(3, query="核对 alpha.py", tool_only=False), [])
            self.assertEqual(self.context(4, query="继续", tool_only=False, compact=True), [])
            self.assertEqual(self.context(5, path="unrelated.py", query=""), [])
            self.assertEqual(self.context(6, query="核对 alpha.py", tool_only=False), [first])
            self.r.config["work_memory"]["max_context_chars"] = 1800
            detailed, = self.context(7, query="核对 alpha.py", tool_only=False)
            self.assertEqual({x["path"] for x in detailed["files"]}, {"alpha.py", "beta.py"})
        self.assertEqual(set(self.exposure(source)), set(baseline))

    def test_rotation_survives_hook_read_snapshot_with_no_cards_and_tiny_budget(self):
        source = self.observed_write("alpha.py")
        self.observed_write("beta.py")
        self.change("alpha.py", "real new content")
        with patch("agent_learning.work_memory.WORK_EXPOSURE_CALLBACK_FILE_LIMIT", 1):
            self.assertEqual(self.context(path="other.py"), [])
            warning, = self.context(1, path="other.py")
            self.assertEqual(warning["memory_id"], source["memory_id"])
            self.assertTrue(warning["file_version_changed"])
            self.assertEqual(self.context(2, path="other.py"), [])

    def test_losing_a_linked_root_inside_the_original_workspace_still_warns(self):
        linked = self.root / "linked"
        linked.mkdir()
        target = linked / "alpha.py"
        target.write_text("linked content", encoding="utf-8")
        settings = json.loads(encode(self.r.config))
        settings["linked_workspaces"] = {self.p: [str(linked.resolve())]}
        self.r.close()
        self.r = Runtime(self.root / "home", config=settings)
        self.addCleanup(self.r.close)
        source = self.observed_write(target.as_posix())
        self.new_task()
        self.r.config["linked_workspaces"] = {}
        warning, = self.context(path="unrelated.py")
        self.assertEqual(warning["memory_id"], source["memory_id"])
        self.assertTrue(warning["source_files_unverified"])
        self.assertIn("工作树范围外", warning["title"])

    def test_no_foreign_label_on_partial_or_mixed_file_sets(self):
        from agent_learning.work_notice_delivery import outside_workspace_only
        target = {"checkout_key": "other", "current_version": {"status": "outside_workspace"}}
        observation = {"reason": "file_state_unverified", "total_count": 1, "checked_count": 1}
        item = {"file_observation": observation, "files": [target], "files_count": 2}
        self.assertFalse(outside_workspace_only(item))
        item["files"].append({"checkout_key": "here", "current_version": {"status": "unavailable"}})
        observation.update(total_count=2, checked_count=2)
        self.assertFalse(outside_workspace_only(item))

    def test_full_sweeps_avoid_rank_writes_and_stale_rotations_cannot_overwrite_a_later_check(self):
        self.observed_write("alpha.py")
        self.observed_write("beta.py")
        statements = []
        self.r.db.set_trace_callback(statements.append)
        try:
            self.assertEqual(self.context(path="unrelated.py"), [])
        finally:
            self.r.db.set_trace_callback(None)
        self.assertFalse(any(s.startswith("UPDATE work_file_check_schedule SET last_checked") for s in statements))
        self.assertEqual([r[0] for r in self.r.db.execute("SELECT last_checked FROM work_file_check_schedule")],
                         [0, 0])
        self.r.db.execute("UPDATE work_file_check_schedule SET last_checked=100")
        with patch("agent_learning.work_memory.WORK_EXPOSURE_CALLBACK_FILE_LIMIT", 1):
            self.assertEqual(self.concurrent_context(2, path="unrelated.py"), [])
        self.assertEqual([r[0] for r in self.r.db.execute("SELECT last_checked FROM work_file_check_schedule")],
                         [120, 120])

    def test_rotation_failure_does_not_hide_real_local_losses_or_warn_about_foreign_history(self):
        first = self.observed_write("alpha.py")
        self.observed_write("beta.py")
        self.new_task()
        self.r.db.execute("CREATE TRIGGER fail_rank BEFORE UPDATE OF last_checked ON work_file_check_schedule "
                          "BEGIN SELECT RAISE(FAIL,'synthetic'); END")
        other = self.root / "other"
        other.mkdir()
        with patch("agent_learning.work_memory.WORK_EXPOSURE_CALLBACK_FILE_LIMIT", 1):
            with patch.object(self, "workspace", other):
                self.assertEqual(self.context(path="other.py"), [])
                self.assertEqual(self.context(1, compact=True), [])
            (self.workspace / "alpha.py").unlink()
            cards = self.context(2) + self.context(3)
        self.assertEqual([c["memory_id"] for c in cards], [first["memory_id"]])
        self.assertTrue(cards[0]["source_files_unverified"])
