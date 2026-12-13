"""SQLite Hook transaction boundaries. All payloads and callbacks are synthetic."""
import copy
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_learning import runtime
from agent_learning.event_capture import business_evidence_digest, prepare_event


class ToolCaptureWorkTests(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.workspace = Path(area.name) / "project"
        self.workspace.mkdir()
        self.runtime = runtime.Runtime(Path(area.name) / "state", config={"event_max_chars": 600})
        self.addCleanup(self.runtime.close)
        self.db = self.runtime.db
        self.project = self.runtime.project(self.workspace)
        self.runtime.task_update(self.project, "chat", "检查本地构建")
        self.base = dict(session_id="chat", cwd=str(self.workspace), turn_id="one", tool_name="Bash",
                         tool_use_id="tool", tool_input={"command": "python -B tests/sample.py"})

    def send(self, kind, **kw):
        return self.runtime.handle_hook({**self.base, "hook_event_name": kind, **kw})

    def check_passes(self, kind, original, **data):
        work = []
        cleaner = runtime.clean_text

        def count(text):
            if text is original:
                work.append(self.db.in_transaction)
            return cleaner(text)

        with patch.object(runtime, "clean_text", count):
            self.send(kind, **data)
        self.assertEqual(work, [False], "the full text should only be sanitized before BEGIN IMMEDIATE")
        self.assertFalse(self.db.in_transaction)

    def test_success_and_failure_sanitize_large_results_once_outside_writer(self):
        for code in (0, 1):
            with self.subTest(exit_code=code):
                self.base["tool_use_id"] = str(code)
                self.send("PreToolUse")
                text = '{"token_count":1200,"public":"result"}\n' * 600
                response = {"exit_code": code, "stdout": text}
                self.check_passes("PostToolUse", text, tool_response=response)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM events WHERE type='PostToolUse'").fetchone()[0], 2)

    def test_large_arguments_and_missing_input_preserve_operation_identity(self):
        command = "python -B tests/sample.py " + "token_count " * 4000
        args = {"command": command, "nested": [{"secret": "fake-value"}]}
        self.check_passes("PreToolUse", command, tool_input=args)
        self.check_passes("PostToolUse", command, tool_input=args, tool_response={"exit_code": 0})
        self.assertEqual([x[0] for x in self.db.execute(
            "SELECT tool_input_digest FROM events WHERE type LIKE '%ToolUse'")], [runtime.digest(runtime.clean(args))] * 2)
        self.base["tool_use_id"] = "other"
        self.send("PreToolUse", tool_input=args)
        self.base.pop("tool_input")
        self.send("PostToolUse", tool_response={"exit_code": 0})
        row = self.db.execute("SELECT payload,tool_input_digest FROM events WHERE type='PostToolUse' "
                              "ORDER BY rowid DESC LIMIT 1").fetchone()
        self.assertIsNone(row["tool_input_digest"])
        self.assertNotIn("tool_input", json.loads(row["payload"]))
        self.assertEqual(self.db.execute("SELECT SUM(conflict) FROM operations").fetchone()[0], 0)

    def test_projection_masks_before_clipping_even_in_fault_and_case_views(self):
        handle = "fa" * 16
        text = "context_handle=" + handle + "\n" + "result " * 3000
        response = {"exit_code": 1, "stderr": text, "password": "fixture-value"}
        original = copy.deepcopy(response)
        self.send("PreToolUse")
        for _ in range(2):
            self.send("PostToolUse", tool_response=response)
        self.assertEqual(response, original)
        rows = self.db.execute("SELECT * FROM events WHERE type='PostToolUse'").fetchall()
        self.assertEqual(len(rows), 1)
        row = rows[0]
        captured = dict(tool_name="Bash", tool_input=self.base["tool_input"], tool_response=response,
                        turn_id="one", agent_identity_known=False)
        self.assertEqual(row["capture_digest"], runtime.digest(runtime.clean(captured)))
        full = {**captured, "host_epoch": self.runtime.session_epoch()}
        self.assertEqual(row["business_digest"], business_evidence_digest(full))
        stored = json.loads(row["payload"])
        self.assertTrue(stored["truncated"])
        self.assertEqual(stored["_native"], self.runtime._native_replay_fingerprint(
            "PostToolUse", full["host_epoch"], response))
        for field in (row["payload"], self.db.execute("SELECT query FROM context_faults").fetchone()[0],
                      self.db.execute("SELECT summary FROM problems").fetchone()[0]):
            self.assertNotIn(handle, field)
            self.assertNotIn("fixture-value", field)

    def test_authoritative_fields_are_frozen_after_phase_guard_and_survive_conflict(self):
        self.send("PreToolUse")
        conflict = {"command": "python -B tests/another.py"}
        self.send("PostToolUse", tool_input=conflict, tool_response={"exit_code": 0})
        row = self.db.execute("SELECT * FROM events WHERE type='PostToolUse'").fetchone()
        self.assertEqual(row["outcome"], "conflict")
        expected = dict(tool_name="Bash", tool_input=conflict, turn_id="one", tool_response={"exit_code": 0},
                        agent_identity_known=False, host_epoch=self.runtime.session_epoch(),
                        operation_conflict=True, observed_outcome="succeeded")
        self.assertEqual(row["payload"], prepare_event(expected, 600)[0])
        self.assertEqual(row["business_digest"], business_evidence_digest(expected))
        seen = []

        def abort():
            seen.append(self.db.in_transaction)
            raise sqlite3.OperationalError("test guard")

        with self.assertRaisesRegex(sqlite3.OperationalError, "test guard"):
            self.runtime.handle_hook({**self.base, "tool_use_id": "guard", "hook_event_name": "PreToolUse"},
                                     _phase_guard=abort)
        self.assertEqual(seen, [True])
        self.assertFalse(self.db.in_transaction)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM operations").fetchone()[0], 1)
