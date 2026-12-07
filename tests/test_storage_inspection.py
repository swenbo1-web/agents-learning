"""The storage reports read the selected project without starting Runtime."""
from __future__ import annotations

from contextlib import closing
from pathlib import Path
import os
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

from agent_learning.runtime import ContractError, Runtime
from agent_learning.storage_counters import install_storage_counters, read_event_counters, refresh_storage_counters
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
        self.assertEqual(report["events"]["source"], "incremental_counters")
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

    def _remove_event_counters(self):
        for action in ("insert", "delete", "update"):
            self.runtime.db.execute(f"DROP TRIGGER IF EXISTS storage_event_counter_{action}")
        self.runtime.db.execute("DROP TABLE IF EXISTS storage_event_hour_counters")
        self.runtime.db.execute("DROP TABLE IF EXISTS storage_event_counter_state")

    def _insert_event(self, db, ident, *, created=0, kind="Synthetic", payload="知识", project=None,
                      conversation="a"):
        db.execute("INSERT INTO events(id,project,conversation,type,outcome,payload,created) "
                   "VALUES(?,?,?,?,?,?,?)", (ident, project or self.project, conversation, kind, "ok", payload, created))

    def _event_usage(self, cutoff):
        with patch("agent_learning.storage_inspection.time.time", return_value=cutoff + 86400):
            return inspect_storage(self.home, self.workspace, days=1, tool_sample=0)["events"]

    def test_counter_backfill_resumes_and_accounts_for_interleaved_event_mutations(self):
        self._remove_event_counters()
        for ident, created in (("10", -3600), ("30", 100), ("50", 3600), ("70", 7200)):
            self._insert_event(self.runtime.db, ident, created=created)
        with self.runtime.transaction():
            install_storage_counters(self.runtime)
        self.assertEqual(self.runtime.db.execute("SELECT COUNT(*) FROM storage_event_hour_counters").fetchone()[0], 0)
        self.assertEqual(self._event_usage(100)["source"], "event_scan")

        first = refresh_storage_counters(self.home, max_rows=2, confirm=True)
        self.assertEqual(first, {"status": "partial", "scope": "shared_database", "processed_rows": 2,
                                 "complete": False, "reason": "row_limit"})
        with closing(sqlite3.connect(self.home / "runtime.sqlite3")) as writer, writer:
            self._insert_event(writer, "20", created=99.5, payload="A🙂\x00C", conversation="b")
            self._insert_event(writer, "40", created=100, payload="新", conversation="b")
            self._insert_event(writer, "90", created=3600, kind="Other")
            writer.execute("UPDATE events SET type='Edited',payload='a',created=100 WHERE id='10'")
            writer.execute("UPDATE events SET project=?,payload='different project' WHERE id='50'", (self.other,))
            writer.execute("UPDATE events SET id='15',conversation='c',created=-3599.5 WHERE id='70'")
            writer.execute("DELETE FROM events WHERE id='30'")
        expected = {cutoff: self._event_usage(cutoff) for cutoff in (-3599.5, 100, 3600)}
        self.assertEqual(expected[100]["rows"], 5)
        self.assertEqual(expected[100]["recent_rows"], 3)
        self.assertEqual(expected[100]["source"], "event_scan")

        second = refresh_storage_counters(self.home, max_rows=2, confirm=True, host="dsh")
        self.assertTrue(second["complete"])
        self.assertEqual(second["processed_rows"], 2)
        self.assertEqual(refresh_storage_counters(self.home, confirm=True)["processed_rows"], 0)
        for cutoff, usage in expected.items():
            with self.subTest(cutoff=cutoff):
                self.assertEqual(self._event_usage(cutoff), {**usage, "source": "incremental_counters"})

        self.runtime.db.execute("DELETE FROM events WHERE id='90'")
        self.assertEqual(self._event_usage(3600)["rows"], 4)
        self.assertEqual(self._event_usage(3600)["recent_rows"], 0)
        self.assertNotIn("Other", [row["type"] for row in self._event_usage(3600)["top_types"]])

    def test_ready_counters_do_not_read_historical_event_bodies_at_an_exact_hour(self):
        self._remove_event_counters()
        with self.runtime.transaction():
            install_storage_counters(self.runtime)
            self._insert_event(self.runtime.db, "old", created=42)
            self._insert_event(self.runtime.db, "new", created=3620, payload="新")

        def authorize(action, table, field, database, source):
            if action == sqlite3.SQLITE_READ and table == "events" and field == "payload":
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        self.runtime.db.set_authorizer(authorize)
        try:
            rows, error = read_event_counters(self.runtime.db, self.project, 3600)
        finally:
            self.runtime.db.set_authorizer(None)
        self.assertIsNone(error)
        self.assertEqual(rows, [{"type": "Synthetic", "rows": 2, "payload_bytes": 9,
                                 "recent_rows": 1, "recent_payload_bytes": 3}])

    def test_counter_backfill_rolls_back_an_interrupted_batch(self):
        self._remove_event_counters()
        self._insert_event(self.runtime.db, "a")
        self._insert_event(self.runtime.db, "b")
        with self.runtime.transaction():
            install_storage_counters(self.runtime)

        from agent_learning.storage_counters import _refresh_batch

        def interrupted(db, *args):
            _refresh_batch(db, *args)
            raise sqlite3.OperationalError("interrupted")

        with patch("agent_learning.storage_counters._refresh_batch", side_effect=interrupted):
            result = refresh_storage_counters(self.home, max_rows=1, confirm=True)
        self.assertEqual((result["processed_rows"], result["reason"]), (0, "query_budget_exceeded"))
        self.assertEqual(self._event_usage(0)["source"], "event_scan")
        result = refresh_storage_counters(self.home, confirm=True)
        self.assertEqual((result["status"], result["processed_rows"]), ("complete", 2))
        self.assertEqual(self._event_usage(0)["rows"], 2)

    def test_partial_cutoff_preserves_lifetime_totals_and_marks_recent_counts_unknown(self):
        counters = [{"type": "Synthetic", "rows": 42, "payload_bytes": 10_000, "recent_rows": 4,
                     "recent_payload_bytes": 1_000}]
        with patch("agent_learning.storage_inspection.read_event_counters",
                   return_value=(counters, "query_budget_exceeded")):
            result = inspect_storage(self.home, self.workspace, tool_sample=0)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["active_knowledge"]["status"], "ok")
        events = result["events"]
        self.assertEqual((events["rows"], events["payload_bytes"]), (42, 10000))
        self.assertIsNone(events["recent_rows"])
        self.assertIsNone(events["top_types"][0]["recent_payload_bytes"])
        self.assertEqual(events["recent_reason"], "query_budget_exceeded")

    def test_missing_event_id_uses_exact_scan_instead_of_counter_undercount(self):
        self._remove_event_counters()
        self._insert_event(self.runtime.db, None)
        with self.runtime.transaction():
            install_storage_counters(self.runtime)
        result = refresh_storage_counters(self.home, confirm=True)
        self.assertEqual(result["reason"], "untracked_event_identity")
        self.assertEqual(self._event_usage(0)["rows"], 1)
        self.assertEqual(self._event_usage(0)["source"], "event_scan")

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
