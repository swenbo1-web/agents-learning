"""Invalidated evidence stays auditable while active projections retire it."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from agent_learning.admin import admin_once
from agent_learning.review_evidence import assert_available_review_events
from agent_learning.runtime import ContractError, Runtime


class InvalidatedWorkAndReviewTests(unittest.TestCase):
    def setUp(self):
        area = TemporaryDirectory(prefix="alp-invalidated-work-")
        self.addCleanup(area.cleanup)
        root = Path(area.name)
        self.workspace = root / "project"
        self.workspace.mkdir()
        (self.workspace / ".git").mkdir()
        self.runtime = Runtime(root / "home", config={})
        self.addCleanup(self.runtime.close)
        self.project = self.runtime.project(self.workspace)

    def capture(self, kind, payload, *, outcome="reported"):
        with self.runtime.transaction():
            event, _ = self.runtime._event(self.project, "chat", kind, payload, outcome=outcome)
            self.runtime._work_capture_event(self.project, event["id"], self.workspace, raw=payload)
        return event["id"]

    def invalidate(self, event):
        # Fixture models only the authoritative transaction's projection; the
        # ledger and operator entry point have their own integration tests.
        self.runtime.db.execute("UPDATE events SET outcome='invalidated' WHERE project=? AND id=?",
                                (self.project, event))

    def test_work_preview_cache_segments_and_summary_retire_with_original_source(self):
        stop = self.capture("Stop", {"last_assistant_message": "zephyr fixture proof " * 100})
        failure = self.capture("PostToolUse", {"tool_name": "exec_command",
            "tool_response": {"exit_code": 1, "stderr": "zephyr genuine failed command"}}, outcome="failed")
        snapshot = self.runtime.work_source_snapshot(self.project, stop)
        summary = self.runtime.record_work_summary(self.project, "fixture-summary",
            {"title": "zephyr summarized proof", "summary": "zephyr derived statement"}, [snapshot], "chat")
        rows = list(self.runtime.db.execute(
            "SELECT m.id,m.event_id FROM work_memories m JOIN events e ON e.project=m.project AND e.id=m.event_id "
            "WHERE m.project=? AND e.type IN ('Stop','PublicMessageSegment')", (self.project,)))
        self.assertGreater(len(rows), 1)
        old = {"memory_id": rows[0]["id"], "revision": 1}
        self.assertEqual(self.runtime.work_read(self.project, old["memory_id"])["status"], "ok")
        self.invalidate(stop)

        remaining = self.runtime.work_search(self.project, "zephyr")["items"]
        self.assertEqual([item["source_event_refs"] for item in remaining], [[failure]])
        self.assertEqual(remaining[0]["state"], "failed")
        for row in rows:
            self.assertEqual(self.runtime.work_source_snapshot(self.project, row["event_id"])["state"], "invalidated")
            with self.assertRaisesRegex(ContractError, "work source invalidated"):
                self.runtime.work_read(self.project, row["id"], section="evidence")
        with self.assertRaisesRegex(ContractError, "work source invalidated"):
            self.runtime.work_read(self.project, summary["id"])
        self.assertEqual(self.runtime.work_validate_items(self.project, [old]), [])
        with self.assertRaisesRegex(ContractError, "work source invalidated"):
            self.runtime.work_record_exposure(self.project, "chat", [{**old, "source_version": "old"}], method="mcp")
        self.runtime.work_rebuild(self.project, self.workspace)
        indexes = {row[0] for row in self.runtime.db.execute("SELECT id FROM work_memory_fts WHERE project=?", (self.project,))}
        self.assertFalse(indexes.intersection({row["id"] for row in rows} | {summary["id"]}))
        stored = self.runtime.db.execute("SELECT payload FROM events WHERE id=?", (stop,)).fetchone()[0]
        self.assertIn("zephyr fixture proof", json.loads(stored)["last_assistant_message"])

    def test_review_hides_invalidated_events_and_keeps_true_failed_evidence(self):
        invalid = self.capture("Stop", {"last_assistant_message": "outdated fixture claim"})
        failed = self.capture("PostToolUse", {"tool_name": "exec_command",
            "tool_response": {"exit_code": 120, "stderr": "confirmed command failed"}}, outcome="failed")
        with self.runtime.transaction():
            mixed = self.runtime._problem(self.project, "chat", "outdated fixture claim mixed", "operation",
                                          [invalid, failed])
            only = self.runtime._problem(self.project, "chat", "outdated fixture claim", "operation", [invalid])
        frozen = self.runtime.review_packet(self.project, mixed["id"])
        omitted = dict(frozen, events=[item for item in frozen["events"] if item["id"] == failed], missing_refs=[])
        assert_available_review_events(self.runtime, self.project, frozen)
        assert_available_review_events(self.runtime, self.project, omitted)
        self.invalidate(invalid)
        with self.assertRaisesRegex(ContractError, "review evidence was invalidated"):
            assert_available_review_events(self.runtime, self.project, frozen)
        with self.assertRaisesRegex(ContractError, "review evidence was invalidated"):
            assert_available_review_events(self.runtime, self.project, omitted)
        packet = self.runtime.review_packet(self.project, mixed["id"])
        self.assertEqual(packet["invalidated_source_count"], 1)
        self.assertEqual([(item["id"], item["outcome"]) for item in packet["events"]], [(failed, "failed")])
        self.assertNotIn("outdated fixture claim", json.dumps(packet))
        self.assertFalse(packet["incomplete"])
        assert_available_review_events(self.runtime, self.project, packet)
        empty = self.runtime.review_packet(self.project, only["id"])
        self.assertTrue(empty["incomplete"])
        self.assertIn("source_invalidated", empty["omission_reasons"])
        self.assertEqual(empty["events"], [])
        self.assertNotIn("outdated fixture claim", json.dumps(empty))

    def test_attempt_only_after_invalidation_has_no_chargeable_review(self):
        attempt = self.capture("PreToolUse", {"tool_name": "exec_command", "tool_input": {"cmd": "fixture"}},
                               outcome="observed")
        invalid = self.capture("PostToolUse", {"tool_name": "exec_command",
            "tool_response": {"exit_code": 0, "stdout": "false verified result"}}, outcome="succeeded")
        with self.runtime.transaction():
            case = self.runtime._problem(self.project, "chat", "false verified result", "operation", [attempt, invalid])
        self.invalidate(invalid)
        packet = self.runtime.review_packet(self.project, case["id"])
        self.assertEqual([row["id"] for row in packet["events"]], [attempt])
        self.assertTrue(packet["incomplete"])
        self.assertIn("source_invalidated", packet["omission_reasons"])
        self.assertNotIn("false verified result", json.dumps(packet))
        self.runtime.config["admin"].update(enabled=True, command=[sys.executable], timeout_seconds=10)
        with patch("agent_learning.admin.subprocess.Popen") as run:
            result = admin_once(self.runtime, self.project, case["id"])
        self.assertEqual(result["status"], "needs_evidence", result)
        self.assertEqual(self.runtime.db.execute("SELECT COUNT(*) FROM admin_calls").fetchone()[0], 0)
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
