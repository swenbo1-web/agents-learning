"""Project quality separates missing Post callbacks from uncertain tool results."""
from contextlib import closing
import json
import sqlite3
import time
import unittest
from unittest.mock import patch

from agent_learning import quality_report
from agent_learning.quality_inspection import inspect_quality
from tests import test_module2_integration as fixtures


class ToolReceiptHealthTests(unittest.TestCase):
    setUp = fixtures.Module2IntegrationTests.setUp
    hook = fixtures.Module2IntegrationTests.hook

    def report(self):
        path = self.workspace.parent / "state" / "runtime.sqlite3"
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as reader:
            reader.execute("PRAGMA query_only=ON")
            report = quality_report.project_quality(reader, self.p)
            self.assertEqual(reader.total_changes, 0)
            result = report["tool_receipts"]
            self.assertNotIn("PRIVATE", json.dumps(result))
            if result["available"]:
                self.assertEqual(sum(result["by_status"].values()), result["checked"])
            return result

    def call(self, key, result=None, **extra):
        self.hook("PreToolUse", turn_id="current", tool_name="Bash", tool_use_id=key,
                  tool_input={"command": "PRIVATE"}, **extra)
        if result is not None:
            self.hook("PostToolUse", turn_id="current", tool_name="Bash", tool_use_id=key,
                      tool_response=result, **extra)

    def test_real_pre_compact_stop_and_late_post(self):
        self.hook("UserPromptSubmit", turn_id="current", prompt="PRIVATE")
        self.call("gap")
        self.call("background", {"session_id": "PRIVATE"})
        self.call("returned", {})
        self.call("terminal", {"exit_code": 1})
        self.call("protocol", {"isError": False})
        self.hook("SessionStart", source="compact")
        self.assertEqual(self.report()["by_status"], {"awaiting_post": 1, "running": 1, "post_unknown": 1,
                         "failed": 1, "call_completed": 1})
        self.hook("Stop", turn_id="current", last_assistant_message="PRIVATE")
        after = self.report()
        self.assertEqual(after["by_status"], {"missing_post_unknown": 1, "running": 1, "post_unknown": 1,
                         "failed": 1, "call_completed": 1})
        self.assertFalse(after["truncated"])
        self.r.task_update(self.p, "chat", "replacement assignment", new_task=True)
        self.hook("PostToolUse", turn_id="current", tool_name="Bash", tool_use_id="gap",
                  tool_response={"exit_code": 0})
        current = self.report()
        self.assertEqual(current["checked"], 5)
        self.assertNotIn("missing_post_unknown", current["by_status"])
        self.assertEqual(current["by_status"]["succeeded"], 1)
        original = self.r.db.execute("SELECT task_id FROM operations WHERE state='succeeded'").fetchone()
        self.assertEqual(original[0], self.a["id"])

    def test_child_owns_its_boundary_and_conflicting_or_denied_calls_are_not_gaps(self):
        self.hook("UserPromptSubmit", turn_id="current", prompt="PRIVATE")
        self.hook("SubagentStart", agent_id="child")
        self.call("gap", agent_id="child")
        self.call("conflict", {"exit_code": 0})
        self.hook("PostToolUse", tool_use_id="conflict", tool_name="Bash", tool_response={"exit_code": 1})
        self.r.config["enforce_task_policy"] = True
        self.call("denied")
        self.hook("Stop", turn_id="current", last_assistant_message="PRIVATE")
        self.assertEqual(self.report()["by_status"], {"awaiting_post": 1, "denied": 1, "conflict": 1})
        self.hook("SubagentStop", agent_id="child")
        self.assertEqual(self.report()["by_status"], {"missing_post_unknown": 1, "denied": 1, "conflict": 1})

    def test_bounded_sample_is_scoped_and_never_guesses_a_broken_binding(self):
        self.call("old", {"exit_code": 1})
        self.call("new", {"exit_code": 0})
        self.r.db.execute("UPDATE operations SET conversation='foreign' WHERE state='succeeded'")
        self.r.db.execute("INSERT INTO events(id,project,conversation,type,outcome,payload,created) "
            "VALUES('PRIVATE','foreign','chat','PreToolUse','unknown','{}',?)", (time.time(),))
        with patch.object(quality_report, "TOOL_RECEIPT_LIMIT", 1):
            result = self.report()
        self.assertTrue(result["truncated"])
        self.assertEqual(result["by_status"], {"unlinked": 1})
        self.r.db.execute("UPDATE events SET created=0 WHERE type='PreToolUse'")
        self.assertEqual(self.report()["checked"], 0)

    def test_project_and_page_counts_and_missing_index(self):
        self.call("one")
        self.call("two", {"exit_code": 0})
        home = self.workspace.parent / "state"
        result = inspect_quality(home, all_projects=True)
        self.assertEqual(result["projects"][0]["tool_receipts"]["checked"], 2)
        self.assertEqual(result["page_summary"]["tool_receipts"]["by_status"], {"awaiting_post": 1, "succeeded": 1})
        self.r.db.execute("DROP INDEX events_project_type")
        self.assertFalse(self.report()["available"])
        self.assertEqual(inspect_quality(home, all_projects=True)["status"], "partial")

    def test_status_without_matching_observation_is_not_a_verified_result(self):
        self.call("inconsistent", {"exit_code": 0})
        self.r.db.execute("UPDATE operations SET observation='unknown'")
        self.assertEqual(self.report()["by_status"], {"post_unknown": 1})
        self.r.db.execute("UPDATE events SET outcome='invalidated' WHERE type='PostToolUse'")
        self.assertEqual(self.report()["by_status"], {"unlinked": 1})

    def test_callback_time_is_not_execution_time_and_late_posts_replace_waits(self):
        self.hook("UserPromptSubmit", turn_id="current", prompt="PRIVATE")
        self.call("slow")
        now = time.time()
        self.r.db.execute("UPDATE events SET created=? WHERE type='PreToolUse'", (now - 184,))
        pending = self.report()
        self.assertEqual(pending["by_status"], {"awaiting_post": 1})
        self.assertEqual(pending["intervals"]["awaiting_ge_60s"], 1)
        self.assertIsNone(pending["intervals"]["max_pre_to_post_s"])
        self.hook("Stop", turn_id="current", last_assistant_message="PRIVATE")
        self.assertEqual(self.report()["intervals"]["awaiting_ge_60s"], 0)
        self.hook("PostToolUse", turn_id="current", tool_name="Bash", tool_use_id="slow",
                  tool_response="Exit code: 0\nWall time: 69.093 seconds\nOutput:\nPRIVATE")
        self.r.db.execute("UPDATE events SET created=? WHERE type='PostToolUse'", (now,))
        arrived = self.report()
        self.assertEqual(arrived["by_status"], {"post_unknown": 1})
        self.assertEqual(arrived["post_unknown_by_tool"], {"Bash": 1})
        self.assertEqual(arrived["intervals"]["max_pre_to_post_s"], 184)
        self.assertEqual(arrived["intervals"]["paired_ge_60s"], 1)
        self.assertEqual(arrived["intervals"]["awaiting_ge_60s"], 0)
        self.assertIsNone(arrived["intervals"]["max_awaiting_s"])

    def test_clock_reversal_private_tool_and_page_rollup(self):
        for name in ("PRIVATE", "view_image", "apply_patch"):
            self.hook("PreToolUse", tool_name=name, tool_use_id=name, tool_input={})
            self.hook("PostToolUse", tool_name=name, tool_use_id=name, tool_response="PRIVATE")
        self.r.db.execute("UPDATE events SET created=0 WHERE type='PostToolUse'")
        result = self.report()
        self.assertEqual(result["post_unknown_by_tool"], {"other": 1, "view_image": 1, "apply_patch": 1})
        self.assertEqual(result["intervals"]["invalid_clock"], 3)
        self.assertIsNone(result["intervals"]["max_pre_to_post_s"])
        report = inspect_quality(self.workspace.parent / "state", all_projects=True)
        page = report["page_summary"]["tool_receipts"]
        self.assertEqual(page["intervals"], result["intervals"])
        self.assertEqual(page["post_unknown_by_tool"], result["post_unknown_by_tool"])

    def test_sampling_does_not_scan_history_or_read_payloads(self):
        with self.r.transaction():
            self.r.db.executemany("INSERT INTO events(id,project,conversation,type,outcome,payload,created) "
                "VALUES(?,?,'history','PreToolUse','unknown','PRIVATE',1)", ((str(i), self.p) for i in range(3000)))
        self.call("recent", {"exit_code": 0})
        path = self.workspace.parent / "state" / "runtime.sqlite3"
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("PRAGMA query_only=ON")
            db.set_authorizer(lambda code, table, column, *_: sqlite3.SQLITE_DENY
                if code == sqlite3.SQLITE_READ and table == "events" and column == "payload" else sqlite3.SQLITE_OK)
            steps = []
            db.set_progress_handler(lambda: steps.append(1) or len(steps) > 100, 100)
            with patch.object(quality_report, "TOOL_RECEIPT_LIMIT", 4):
                result = quality_report._tool_receipts(db, self.p, 2, time.time())
        self.assertEqual(result["by_status"], {"succeeded": 1})
        self.assertTrue(result["truncated"])
