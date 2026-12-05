"""The storage reports read the selected project without starting Runtime."""
from __future__ import annotations

from pathlib import Path
import os
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

from agent_learning.runtime import ContractError, Runtime
from agent_learning.storage_inspection import inspect_storage


class StorageInspectionTests(unittest.TestCase):
    def setUp(self):
        parent = Path(__file__).resolve().parents[1] / "build" / "local" / "storage-inspection"
        parent.mkdir(parents=True, exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=parent)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.home = self.root / "home"
        self.workspace = self.root / "selected"
        self.other_workspace = self.root / "other"
        self.workspace.mkdir()
        self.other_workspace.mkdir()
        config = self.root / "config.json"
        config.write_text('{}', encoding="utf-8")
        environment = patch.dict(os.environ, {"ALP_CONFIG": str(config), "ALP_HOME": str(self.home)})
        environment.start()
        self.addCleanup(environment.stop)
        self.runtime = Runtime(self.home, config={"admin": {"enabled": False},
            "scheduler": {"enabled": False}, "software_updates": {"enabled": False}})
        self.addCleanup(self.runtime.close)
        self.project = self.runtime.project(self.workspace)
        self.other = self.runtime.project(self.other_workspace)

    def record(self, project, conversation, text, *, ago=0):
        event = self.runtime.record_event(project, conversation, "Synthetic", {"message": text})
        if ago:
            self.runtime.db.execute("UPDATE events SET created=? WHERE id=?", (time.time() - ago, event["id"]))
        return len(event["payload"].encode("utf-8"))

    def test_usage_reads_committed_wal_and_counts_only_selected_project(self):
        recent = self.record(self.project, "a", "当前项目 metadata")
        past = self.record(self.project, "a", "past", ago=15 * 86400)
        self.record(self.other, "b", "unrelated nonempty data")
        self.runtime.db.execute("INSERT INTO active VALUES(?,?,?)", (self.other, "other knowledge", 1))
        file_state = {name: (self.home / name).read_bytes() for name in ("runtime.sqlite3", "runtime.sqlite3-wal")}

        with patch.object(Runtime, "__init__", side_effect=AssertionError("started writable Runtime")):
            report = inspect_storage(self.home, self.workspace, days=7, tool_sample=0)

        self.assertEqual(report["status"], "ok")
        self.assertTrue(report["read_only"])
        self.assertEqual(report["project_id"], self.project)
        self.assertEqual(report["shared_database"]["scope"], "shared_database")
        self.assertEqual(report["events"]["rows"], 2)
        self.assertEqual(report["events"]["recent_rows"], 1)
        self.assertEqual(report["events"]["payload_bytes"], recent + past)
        self.assertEqual(report["events"]["recent_payload_bytes"], recent)
        self.assertEqual(report["events"]["top_types"][0]["type"], "Synthetic")
        self.assertEqual(report["active_knowledge"]["rows"], 0)
        self.assertNotIn("tool_parameter_sample", report)
        self.assertNotIn("unrelated", str(report))
        self.assertEqual(file_state, {name: (self.home / name).read_bytes() for name in file_state})

    def test_cleanup_returns_a_preview_and_no_estimated_file_reclaim(self):
        self.runtime.db.execute("INSERT INTO work_file_observations VALUES(?,?,?,?,?,?,?,?,?)",
            (self.project, "codex", "a", "proof", time.time(), 1, 1, 0, "{}"))
        result = inspect_storage(self.home, self.workspace, cleanup_days=30)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["mode"], "cleanup_preview")
        self.assertEqual(result["retain_days"], 30)
        self.assertIsNone(result["filesystem_reclaim_bytes"])
        self.assertNotIn("events", result)
        self.assertEqual(self.runtime.db.execute("SELECT COUNT(*) FROM work_file_observations").fetchone()[0], 1)

    def test_usage_samples_runtime_events_from_all_hosts_in_the_same_project(self):
        for host in ("codex", "dsh", "antigravity"):
            runtime = Runtime(self.home, host=host, config={"admin": {"enabled": False},
                "scheduler": {"enabled": False}, "software_updates": {"enabled": False}})
            self.addCleanup(runtime.close)
            conversation = runtime.host_conversation("tools-" + host)
            payload = {"cwd": str(self.workspace), "session_id": conversation, "tool_name": "Read",
                       "tool_input": {"file_path": "example.txt"}, "tool_use_id": "one"}
            if host != "antigravity":
                runtime.handle_hook({**payload, "hook_event_name": "PreToolUse"}, context_delivery=False)
            runtime.handle_hook({**payload, "hook_event_name": "PostToolUse",
                                 "tool_response": {"exit_code": 0}}, context_delivery=False)

        result = inspect_storage(self.home, self.workspace)
        sample = result["tool_parameter_sample"]
        self.assertEqual(result["status"], "ok")
        self.assertEqual(sample["sampled_post"], 3)
        self.assertEqual(sample["paired"], 2)
        self.assertEqual(sample["equal_input_pairs"], 2)
        self.assertGreater(sample["repeated_input_bytes"], 0)
        self.assertNotIn("example.txt", str(result))

    def test_timed_out_usage_is_unknown_and_other_sections_are_returned(self):
        with patch("agent_learning.storage_inspection._events", side_effect=sqlite3.OperationalError("interrupted")):
            result = inspect_storage(self.home, self.workspace, tool_sample=0)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["events"], {"status": "unavailable", "reason": "query_budget_exceeded"})
        self.assertEqual(result["active_knowledge"]["status"], "ok")

    def test_unregistered_and_missing_home_are_read_only_errors(self):
        unrelated = self.root / "unregistered"
        unrelated.mkdir()
        with self.assertRaises(ContractError):
            inspect_storage(self.home, unrelated)
        with self.assertRaises(ContractError):
            inspect_storage(self.root / "absent-home", self.workspace)
        self.assertFalse((self.root / "absent-home").exists())
        self.assertFalse(self.runtime.db.execute("SELECT 1 FROM project_paths WHERE path=?",
            (os.path.normcase(str(unrelated)),)).fetchone())

    def test_range_and_workspace_validation_precedes_database_access(self):
        options = ({"days": 0}, {"days": 91}, {"tool_sample": 2001}, {"tool_sample": False},
                   {"cleanup_days": 0}, {"cleanup_days": 3651})
        with patch("agent_learning.storage_inspection.open_workspace_link_view",
                   side_effect=AssertionError("invalid request opened storage")):
            for arguments in options:
                with self.subTest(arguments=arguments), self.assertRaises(ContractError):
                    inspect_storage(self.home, self.workspace, **arguments)
            with self.assertRaises(ContractError):
                inspect_storage(self.home, "relative/workspace")


if __name__ == "__main__":
    unittest.main()
