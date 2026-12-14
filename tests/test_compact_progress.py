"""Repeated compaction can recover a current file index without manufacturing a handoff."""
import sqlite3
import unittest
from unittest.mock import patch

from agent_learning import compact_progress
from agent_learning.runtime import encode
from tests import test_work_notice_edges1445 as fixtures, test_work_notice_focus as focus


class CompactProgressTests(unittest.TestCase):
    def setUp(self):
        self.f = focus.WorkNoticeFocusTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()

    def compact(self, **kwargs):
        return self.f.cards(self.f.r._context(self.f.p, self.f.conversation, workspace=self.f.workspace,
            query="edgefocus ledger ordering", compact=True, context_handle=self.f.handle, **kwargs))

    def seed_recovery(self, older="edgefocus ledger ordering phase 093 sample."):
        self.f.r.config["work_memory"]["max_context_chars"] = 600
        for text in (older, "edgefocus ledger ordering phase 110 sample."):
            fixtures.WorkNoticeEdgeTests.source(self.f, text)
        cards = self.compact()
        self.assertEqual(len(cards), 2)
        return cards

    def test_second_compact_can_exchange_only_repeated_background_for_new_task_file(self):
        first = self.seed_recovery()
        source = self.f.observed_write("alpha.py")
        top, progress = self.compact()
        self.assertEqual(top, first[0])
        self.assertEqual(progress["memory_id"], source["memory_id"])
        self.assertEqual(progress["files"], [{"path": "alpha.py"}])
        self.assertNotIn("summary", progress)
        self.assertIn("待核实", progress["title"])
        self.assertEqual((progress["state"], progress["validation_level"], progress["read_required"]),
                         ("unknown", "tool_observed", True))
        self.assertEqual(self.compact(), first, "an old write cannot perpetually replace history")

    def test_each_later_compact_can_show_new_activity_without_acknowledging_displaced_history(self):
        first = self.seed_recovery()
        for path in ("alpha.py", "beta.py", "gamma.py"):
            source = self.f.observed_write(path)
            top, progress = self.compact()
            self.assertEqual(top, first[0])
            self.assertEqual(progress["memory_id"], source["memory_id"])
            self.assertEqual(progress["files"], [{"path": path}])
            prior = self.f.r.db.execute("SELECT context_epoch FROM work_exposures WHERE memory_id=?",
                                      (first[1]["memory_id"],)).fetchone()
            self.assertEqual(prior[0], 1)
        self.assertEqual(self.compact(), first)

    def test_native_compact_reuses_the_focus_and_shows_only_the_observed_patch_path(self):
        self.f.task = self.f.r.task_update(self.f.p, self.f.conversation, "edgefocus ledger ordering", new_task=True,
            expected_task_id=self.f.task["id"], expected_write_version=self.f.task["write_version"])
        self.f.r.config["work_memory"]["max_context_chars"] = 600
        for n in ("093", "110"):
            fixtures.WorkNoticeEdgeTests.source(self.f, "edgefocus ledger ordering phase " + n + " sample.")

        def hook(kind, **event):
            result = self.f.r.handle_hook(dict(hook_event_name=kind, cwd=str(self.f.workspace),
                                             session_id=self.f.conversation, **event))
            self.assertNotIn("systemMessage", result)
            text = result.get("hookSpecificOutput", {}).get("additionalContext", "")
            self.assertLessEqual(len(text), self.f.r.config["injection_max_chars"])
            return self.f.cards(text)

        hook("UserPromptSubmit", prompt="edgefocus ledger ordering")
        first = hook("SessionStart", source="compact")
        for path in ("alpha.py", "beta.py"):
            args = dict(tool_name="apply_patch", tool_use_id="patch-" + path,
                        tool_input={"patch": "*** Begin Patch\n*** Update File: " + path + "\n*** End Patch"})
            self.assertFalse(hook("PreToolUse", **args))
            self.f.change(path, "current work")
            self.assertFalse(hook("PostToolUse", **args,
                                  tool_response="Success. Updated the following files:\nM " + path + "\n"))
            top, progress = hook("SessionStart", source="compact")
            self.assertEqual(top, first[0])
            self.assertNotIn("summary", progress)
            self.assertEqual(progress["files"], [{"path": path}])
            self.assertEqual(progress["state"], "unknown")
        self.assertNotIn("结果待核实", encode(hook("SessionStart", source="clear")))

    def test_recovery_preserves_constraints_even_when_a_fresh_write_exists(self):
        first = self.seed_recovery("edgefocus ledger ordering: never discard the order key.")
        self.assertIn("order key", first[1]["title"])
        self.f.observed_write("alpha.py")
        self.assertEqual(self.compact(), first)

    def test_recovery_preserves_counterexample_even_if_a_short_title_loses_it(self):
        first = self.seed_recovery("edgefocus ledger ordering: 反例见旧版排序日志，批次记录 093。")
        self.f.observed_write("alpha.py")
        self.assertEqual(self.compact(), first)

    def test_recovery_does_not_infer_a_file_from_other_checkout_or_task(self):
        first = self.seed_recovery()
        self.f.observed_write("alpha.py")
        other = self.f.root / "other-checkout"
        other.mkdir()
        with patch.object(self.f, "workspace", other):
            self.assertEqual(self.compact(), first)
        self.f.new_task()
        self.assertEqual(self.compact(), first)

    def test_recovery_does_not_repeat_an_old_write_or_claim_a_missing_file(self):
        self.f.observed_write("alpha.py")
        first = self.seed_recovery()
        self.assertEqual(self.compact(), first)
        self.f.observed_write("beta.py")
        (self.f.workspace / "beta.py").unlink()
        cards = self.compact()
        self.assertTrue(cards[0]["source_files_unverified"])
        self.assertNotIn("结果待核实", encode(cards))

    def test_recovery_falls_back_when_the_target_changes_before_assembly(self):
        first = self.seed_recovery()
        self.f.observed_write("alpha.py")
        offer = compact_progress.recent_write

        def change_after_offer(*args):
            item = offer(*args)
            self.assertIsNotNone(item)
            self.f.change("alpha.py", "updated between recall and delivery")
            return item

        with patch.object(compact_progress, "recent_write", side_effect=change_after_offer) as probe:
            self.assertEqual(self.compact(), first)
            probe.assert_called_once()
        self.assertTrue(self.f.context(31)[0]["file_version_changed"])

    def test_recovery_rechecks_task_owner_even_if_evidence_digest_is_the_same(self):
        first = self.seed_recovery()
        source = self.f.observed_write("alpha.py")
        offer = compact_progress.recent_write

        def change_owner(*args):
            item = offer(*args)
            self.assertIsNotNone(item)
            with self.f.r.transaction():
                self.f.r.db.execute("UPDATE work_memories SET task_revision=task_revision+1 WHERE id=?",
                                  (source["memory_id"],))
            return item

        with patch.object(compact_progress, "recent_write", side_effect=change_owner) as probe:
            self.assertEqual(self.compact(), first)
            probe.assert_called_once()

    def test_recovery_does_not_displace_history_when_optional_recheck_fails(self):
        first = self.seed_recovery()
        source = self.f.observed_write("alpha.py")
        validate = self.f.r.work_validate_items
        attempted = []

        def revalidate(project, items, **kwargs):
            if items[0]["memory_id"] == source["memory_id"]:
                attempted.append(True)
                raise sqlite3.OperationalError("unavailable optional index")
            return validate(project, items, **kwargs)

        with patch.object(self.f.r, "work_validate_items", side_effect=revalidate):
            self.assertEqual(self.compact(), first)
        self.assertEqual(attempted, [True])

    def test_recovery_rereads_the_observed_file_link_and_rejects_retargeting(self):
        first = self.seed_recovery()
        source = self.f.observed_write("alpha.py")
        offer = compact_progress.recent_write

        def change_path(*args):
            item = offer(*args)
            self.assertIsNotNone(item)
            metadata = (self.f.workspace / "beta.py").stat()
            version = dict(item["version"], mtime_ns=metadata.st_mtime_ns, size=metadata.st_size)
            with self.f.r.transaction():
                self.f.r.db.execute("UPDATE work_file_links SET relative_path='beta.py', version=? WHERE event_id=?",
                                  (encode(version), source["event"]["id"]))
            return item

        with patch.object(compact_progress, "recent_write", side_effect=change_path) as probe:
            self.assertEqual(self.compact(), first)
            probe.assert_called_once()

    def test_recovery_does_not_scan_beyond_recent_conversation_window(self):
        first = self.seed_recovery()
        self.f.observed_write("alpha.py")
        for i in range(12):
            with self.f.r.transaction():
                payload = {"prompt": "unrelated material %d" % i}
                event, _ = self.f.r._event(self.f.p, self.f.conversation, "UserPromptSubmit", payload,
                                         task_id=self.f.task["id"], task_revision=1, outcome="reported")
                self.f.r._work_capture_event(self.f.p, event["id"], self.f.workspace, raw=payload)
        self.assertEqual(self.compact(), first)

    def test_recovery_keeps_the_fitting_index_instead_of_clipping_an_edit_path(self):
        first = self.seed_recovery()
        path = "long-" + "a" * 118 + ".py"
        self.f.change(path, "new")
        source = self.f.observed_write(path)
        self.assertEqual(self.compact(), first)
        self.assertEqual(self.f.r.db.execute("SELECT context_epoch FROM work_exposures WHERE memory_id=?",
                                          (source["memory_id"],)).fetchone()[0], 0)

    def test_recovery_stops_at_latest_unusable_edit_and_ignores_manual_history_replays(self):
        first = self.seed_recovery()
        self.f.observed_write("alpha.py")
        self.f.observed_write("beta.py", "gamma.py")
        self.assertEqual(self.compact(), first)
        with self.f.r.transaction():
            self.f.r.db.execute("UPDATE work_exposures SET method='mcp' WHERE memory_id=?",
                              (first[1]["memory_id"],))
        self.f.observed_write("beta.py")
        self.assertEqual(self.compact(), first)

    def test_recovery_prefers_a_healthy_handoff_over_file_activity(self):
        from tests.test_handoff_context_efficiency import HandoffContextEfficiencyTests
        self.seed_recovery()
        self.f.observed_write("alpha.py")
        mid, _ = HandoffContextEfficiencyTests.record(self.f, "edgefocus ledger ordering. Next step: verify key.")
        cards = self.compact()
        self.assertTrue(any(c.get("reference_role") == "task_handoff" and c["memory_id"] == mid for c in cards))
        self.assertNotIn("结果待核实", encode(cards))
