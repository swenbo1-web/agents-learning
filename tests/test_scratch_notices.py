"""Passive checking of task-created temporary files stays evidence-bound."""
import json
import unittest
from unittest.mock import patch

from agent_learning.runtime import digest
from agent_learning.work_files import current_file_version
from tests import test_work_notice_focus as fixtures


class ScratchNoticeTests(unittest.TestCase):
    setUp = fixtures.WorkNoticeFocusTests.setUp
    change = fixtures.WorkNoticeFocusTests.change
    cards = staticmethod(fixtures.WorkNoticeFocusTests.cards)
    item = fixtures.WorkNoticeFocusTests.item
    context = fixtures.WorkNoticeFocusTests.context
    exposure = fixtures.WorkNoticeFocusTests.exposure
    path = "Saved/Bench-20260101/Measure.cpp"

    def hook(self, kind, **fields):
        return self.r.handle_hook(dict(
            {"cwd": str(self.workspace), "session_id": self.conversation, "turn_id": "turn",
             "hook_event_name": kind}, **fields))

    def write(self, *, add=False, other=False, large=False):
        self.sequence += 1
        target = self.workspace / self.path
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = dict(session_id="other" if other else self.conversation,
                       tool_use_id=f"edit-{self.sequence}", tool_name="apply_patch",
                       tool_input={"patch": "*** Begin Patch\n*** " + ("Add" if add else "Update")
                                   + " File: " + self.path + "\n+" + "data" * (10000 if large else 1)
                                   + "\n*** End Patch"})
        self.hook("PreToolUse", **payload)
        self.change(self.path, "initial" * self.sequence)
        self.hook("PostToolUse", tool_response="Success. Updated the following files:\n"
                  + ("A " if add else "M ") + self.path, **payload)

    def initial_notice(self, *, existing=False):
        if existing:
            (self.workspace / self.path).parent.mkdir(parents=True, exist_ok=True)
            self.change(self.path, "preexisting")
        self.write(add=not existing)
        self.write()
        row = self.r.db.execute("SELECT id, event_id FROM work_memories WHERE project=? AND conversation=? "
                                "ORDER BY rowid DESC LIMIT 1", (self.p, self.conversation)).fetchone()
        self.source = {"memory_id": row["id"], "event_id": row["event_id"]}
        self.r.work_record_exposure(self.p, self.conversation, [self.item(self.source)], method="hook",
                                    task_state=self.task, workspace=self.workspace)
        self.write()
        first, = self.context()
        self.assertTrue(first["file_version_changed"])
        self.assertEqual(first["files"][0]["path"], self.path)
        return self.exposure(self.source)

    def test_busy_scratch_file_collapses_passive_changes_until_latest_is_due(self):
        baseline = self.initial_notice()
        for seconds in (31, 63, 122, 179):
            self.change(self.path, "data" * seconds)
            self.assertEqual(self.context(seconds), [])
            self.assertEqual(self.exposure(self.source), baseline)
        last, = self.context(180)
        self.assertEqual(last["memory_id"], self.source["memory_id"])
        self.assertTrue(last["file_version_changed"])
        self.assertEqual(self.exposure(self.source)[self.path],
                         digest(current_file_version(self.path, self.workspace)))
        self.assertEqual(self.context(400), [])

    def test_full_hook_sequence_with_partial_patch_index_recovery_and_quiet_tail(self):
        self.write(add=True)
        self.write(large=True)
        self.write()
        for i in range(14):
            with patch("agent_learning.work_notice_delivery.time.time",
                       return_value=self.now + (45 * i if i < 13 else 720)):
                if i == 7:
                    self.hook("SessionStart", source="compact")
                if 0 < i < 13:
                    self.change(self.path, "run" * i)
                fields = dict(tool_name="Bash", tool_use_id=f"run-{i}", tool_input={"command": "build"})
                self.hook("PreToolUse", **fields)
                self.hook("PostToolUse", **fields, tool_response="ok")
        rows = self.r.db.execute("SELECT created,cards FROM context_output_observations "
            "WHERE project=? AND conversation=? ORDER BY rowid", (self.p, self.conversation))
        updates = [(round(row["created"] - self.now), card) for row in rows
                   for card in json.loads(row["cards"]) if card["kind"] == "file_update"]
        self.assertEqual([t for t, _ in updates], [0, 180, 315, 495, 720])
        self.assertTrue(all(card.get("file_state_digest") for _, card in updates))
        self.assertEqual(self.exposure({"memory_id": updates[-1][1]["item_id"]})[self.path],
                         digest(current_file_version(self.path, self.workspace)))

    def test_explicit_file_read_and_compaction_keep_latest_state(self):
        self.initial_notice()
        self.change(self.path, "second")
        self.assertFalse(self.context(31, path="alpha.py"))
        self.assertTrue(self.context(32, path=self.path))
        self.change(self.path, "third")
        self.assertFalse(self.context(65))
        self.assertTrue(self.context(66, compact=True, tool_only=False))
        self.change(self.path, "fourth")
        self.assertTrue(self.context(100, query="请核对 Measure.cpp", tool_only=False))

    def test_normal_sources_and_preexisting_or_shared_paths_keep_short_cooldown(self):
        for path, existing, shared in (("Source/Measure.cpp", False, False),
                                      ("Saved/Config/Input.ini", False, False),
                                      ("tmp/existing.py", True, False),
                                      ("tmp/shared.py", False, True)):
            with self.subTest(path=path):
                self.path = path
                self.initial_notice(existing=existing)
                if shared:
                    self.write(other=True)
                else:
                    self.change(path, "outside")
                self.assertTrue(self.context(31))

    def test_missing_restored_and_source_changes_are_not_deferred(self):
        self.initial_notice()
        (self.workspace / self.path).unlink()
        lost, = self.context(1)
        self.assertTrue(lost["source_files_unverified"])
        self.change(self.path, "reappeared")
        self.assertTrue(self.context(2))
        self.r.db.execute("UPDATE events SET payload='{}' WHERE id=?", (self.source["event_id"],))
        self.assertTrue(self.context(3)[0]["source_changed"])

    def test_no_optional_lookup_or_uncertain_identity_can_silence_a_notice(self):
        self.initial_notice()
        self.change(self.path, "other")
        self.r.db.execute("DROP INDEX work_files_target")
        self.assertTrue(self.context(35))

    def test_damaged_or_incomplete_history_does_not_extend_cooldown(self):
        self.initial_notice()
        self.change(self.path, "next")
        self.r.db.execute("UPDATE work_file_links SET version='{}' WHERE rowid IN "
                          "(SELECT rowid FROM work_file_links ORDER BY rowid LIMIT 1)")
        self.assertTrue(self.context(31))

    def test_writer_operation_must_agree_with_originating_task(self):
        self.initial_notice()
        self.change(self.path, "next")
        self.r.db.execute("UPDATE operations SET task_revision=task_revision+1 "
                          "WHERE rowid=(SELECT min(rowid) FROM operations)")
        self.assertTrue(self.context(31))

    def test_large_file_history_falls_back_even_with_only_extra_reads(self):
        self.initial_notice()
        self.change(self.path, "next")
        self.r.db.executemany(
            "INSERT INTO work_file_links SELECT project,?,checkout_key,relative_path,path_key,'read_target',version "
            "FROM work_file_links WHERE event_id=?",
            ((f"read-{i}", self.source["event_id"]) for i in range(40)))
        self.assertTrue(self.context(31))

    def test_unshown_update_does_not_renew_interval_or_acknowledge_state(self):
        first = self.initial_notice()
        self.change(self.path, "new")
        self.r.config["injection_max_chars"] = 128
        self.assertFalse(self.context(180))
        self.assertEqual(self.exposure(self.source), first)
        self.r.config["injection_max_chars"] = 2400
        self.assertTrue(self.context(181))

    def test_deferred_receipts_never_cover_a_new_contract_or_ephemeral_input(self):
        self.initial_notice()
        self.change(self.path, "new")
        self.assertTrue(self.context(31, delivery="ephemeral"))
        self.change(self.path, "next")
        self.r.task_update(self.p, self.conversation, "new revision", expected_task_id=self.task["id"],
                           expected_write_version=self.task["write_version"])
        self.assertTrue(self.context(62))


if __name__ == "__main__":
    unittest.main()
