"""Tool callbacks under SQLite contention. No host, model, or installed store."""
from contextlib import closing, contextmanager
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from agent_learning.runtime import Runtime
from agent_learning.sqlite_policy import busy_timeout, hook_writes, is_busy_error


class ToolHookContentionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.workspace = Path(tmp.name) / "work"
        self.workspace.mkdir()
        self.home = Path(tmp.name) / "home"
        self.open_runtime()
        self.p = self.r.project(self.workspace)

    def open_runtime(self):
        self.r = Runtime(self.home, config={"scheduler": {"enabled": False}, "admin": {"enabled": False}})
        self.addCleanup(self.r.close)

    @contextmanager
    def writer(self, release_after=None):
        with closing(sqlite3.connect(self.home / "runtime.sqlite3", check_same_thread=False)) as db:
            db.execute("BEGIN IMMEDIATE")
            if release_after is None:
                yield
                return
            timer = threading.Timer(release_after, db.rollback)
            timer.start()
            try:
                yield
            finally:
                timer.join()

    def event(self, kind="PreToolUse", operation="tool", **kwargs):
        args = dict(session_id="thread", cwd=str(self.workspace), hook_event_name=kind,
                    tool_use_id=operation, tool_name="read", tool_input={"path": "notes.md"})
        if kind == "PostToolUse":
            args["tool_response"] = {"exit_code": 0}
        return {**args, **kwargs}

    def count(self, kind):
        return self.r.db.execute("SELECT count(*) FROM events WHERE project=? AND conversation=? AND type=?",
                                 (self.p, "thread", kind)).fetchone()[0]

    def test_transient_writer_waits_once_per_tool_event_and_keeps_the_pair(self):
        with busy_timeout(self.r.db, 20):
            for kind in ("PreToolUse", "PostToolUse"):
                with self.writer(.22):
                    self.r.handle_hook(self.event(kind))
                self.assertEqual(self.r.db.execute("PRAGMA busy_timeout").fetchone()[0], 20)
                self.assertFalse(self.r.db.in_transaction)
                self.assertEqual(self.count(kind), 1)
        row = self.r.db.execute("SELECT decision,observation,conflict FROM operations WHERE project=?", (self.p,))
        self.assertEqual([tuple(x) for x in row], [("observed", "succeeded", 0)])

    def test_exhausted_writer_does_not_claim_commit_or_retry(self):
        with self.writer(), patch("agent_learning.sqlite_policy.busy_timeout",
                                  side_effect=lambda db, ms: busy_timeout(db, 30)) as wait:
            for kind in ("PreToolUse", "PostToolUse"):
                with self.assertRaises(sqlite3.OperationalError) as caught:
                    self.r.handle_hook(self.event(kind))
                self.assertTrue(is_busy_error(caught.exception))
                self.assertEqual(self.count(kind), 0)
                self.assertFalse(self.r.db.in_transaction)
                self.assertEqual(self.r.db.execute("PRAGMA busy_timeout").fetchone()[0], 1500)
            self.assertEqual(wait.call_count, 2)

    def test_busy_after_prompt_commit_keeps_one_event_and_no_unchecked_output(self):
        data = {"hook_event_name": "UserPromptSubmit", "session_id": "thread", "cwd": str(self.workspace),
                "turn_id": "prompt", "prompt": "Inspect the receipt"}
        with patch.object(self.r, "_context", side_effect=sqlite3.OperationalError(
                "database is locked: private")) as context:
            answer = self.r.handle_hook(data)
        context.assert_called_once()
        self.assertEqual(self.count("UserPromptSubmit"), 1)
        self.assertIn("[event_recorded] (UserPromptSubmit/context/database_busy)", answer["systemMessage"])
        self.assertNotIn("private", str(answer))
        self.assertNotIn("additionalContext", str(answer))
        self.assertNotIn("context_handle", str(answer))
        data["turn_id"] = "another"
        with patch.object(self.r, "_context", side_effect=sqlite3.OperationalError("no such table")):
            with self.assertRaisesRegex(sqlite3.OperationalError, "no such table"):
                self.r.handle_hook(data)

    def test_phase_deadline_does_not_restart_for_core_or_native_receipt(self):
        def wait_ms():
            return self.r.db.execute("PRAGMA busy_timeout").fetchone()[0]

        with patch("agent_learning.sqlite_policy.monotonic", return_value=10.0) as clock:
            with hook_writes(self.r, "PostToolUse"):
                with self.r.transaction(event_write=True):
                    self.assertEqual(wait_ms(), 4500)
                with self.r.transaction():
                    self.assertEqual(wait_ms(), 1500)
                clock.return_value = 14.0
                with hook_writes(self.r, "PostToolUse"):
                    with self.r.transaction(event_write=True):
                        self.assertEqual(wait_ms(), 500)
                    with busy_timeout(self.r.db, 0), self.r.transaction():
                        self.assertEqual(wait_ms(), 0)
                with self.r.transaction():
                    self.assertEqual(wait_ms(), 500)
                clock.return_value = 15.0
                # An expired budget still permits an uncontended commit.
                with self.r.transaction(event_write=True):
                    self.assertEqual(wait_ms(), 0)
                with self.writer(), self.assertRaises(sqlite3.OperationalError) as exc:
                    with self.r.transaction(event_write=True):
                        self.fail("writer is still held")
                self.assertTrue(is_busy_error(exc.exception))
            self.assertEqual(wait_ms(), 1500)
            self.assertFalse(self.r.db.in_transaction)
            with self.r.transaction(event_write=True):
                self.assertEqual(wait_ms(), 1500)

    def test_short_capture_replay_does_not_inherit_live_window_or_mask_exception(self):
        with self.assertRaisesRegex(ValueError, "abort"), hook_writes(
                self.r, "PostToolUse", replay=True), hook_writes(self.r, "PostToolUse"):
            with self.r.transaction(event_write=True):
                self.assertLessEqual(self.r.db.execute("PRAGMA busy_timeout").fetchone()[0], 700)
                raise ValueError("abort")
        self.assertFalse(self.r.db.in_transaction)
        self.assertEqual(self.r.db.execute("PRAGMA busy_timeout").fetchone()[0], 1500)
        with hook_writes(self.r, "Interrupt"), self.r.transaction(event_write=True):
            self.assertEqual(self.r.db.execute("PRAGMA busy_timeout").fetchone()[0], 1500)
        with hook_writes(self.r, "UserPromptSubmit"), self.r.transaction(event_write=True):
            self.assertGreater(self.r.db.execute("PRAGMA busy_timeout").fetchone()[0], 3500)

    def test_existing_binding_does_not_acquire_a_writer_or_accept_a_different_project(self):
        from agent_learning.runtime import ContractError
        self.r.bind_session(self.p, "existing")
        with self.writer(), busy_timeout(self.r.db, 0):
            self.assertEqual(self.r.bind_session(self.p, "existing"), self.p)
            with self.assertRaisesRegex(ContractError, "different workspace"):
                self.r.bind_session("other", "existing")
            with self.assertRaises(sqlite3.OperationalError):
                self.r.bind_session(self.p, "new")

    def test_long_conversation_upgrade_and_interrupt_only_touch_open_operations(self):
        from agent_learning.runtime_storage import _signature, storage_ready

        task = self.r.task_update(self.p, "thread", "work")
        self.r.handle_hook(self.event(operation="started"), context_delivery=False)
        self.r.handle_hook(self.event(operation="background"), context_delivery=False)
        self.r.handle_hook(self.event("PostToolUse", operation="background",
                                      tool_response={"session_id": "worker"}), context_delivery=False)
        db = self.r.db
        with self.r.transaction():
            db.execute("DROP INDEX operations_inflight")
            db.executemany("INSERT INTO operations(project,id,conversation,task_id,task_revision,state,last_event) "
                           "VALUES(?,?,'thread',?,1,'call_completed','old')",
                           ((self.p, str(i), task["id"]) for i in range(10000)))
            db.execute("UPDATE runtime_storage_receipt SET signature=?,schema_cookie=?",
                       (_signature().split(':startup')[0] + ':startup22', db.execute("PRAGMA schema_version").fetchone()[0]))
        self.assertFalse(storage_ready(self.r))
        self.open_runtime()
        self.assertTrue(storage_ready(self.r))
        self.assertEqual(self.r.task(self.p, "thread"), task)
        statements = []
        self.r.db.set_trace_callback(statements.append)
        try:
            with patch.object(self.r, "_work_repair_safely", side_effect=AssertionError("optional work")):
                self.r.handle_hook(dict(session_id="thread", cwd=str(self.workspace), hook_event_name="Interrupt"))
        finally:
            self.r.db.set_trace_callback(None)
        updates = [sql for sql in statements if sql.startswith("UPDATE operations SET state='unknown'")]
        self.assertTrue(updates)
        plan = self.r.db.execute("EXPLAIN QUERY PLAN " + updates[0]).fetchall()
        self.assertTrue(any("operations_inflight" in row[3] for row in plan), [tuple(row) for row in plan])
        self.assertEqual(dict(self.r.db.execute("SELECT state,count(*) FROM operations GROUP BY state")),
                         {"call_completed": 10000, "unknown": 2})
        self.assertEqual(self.r.task(self.p, "thread")["status"], "paused")

    def test_first_registration_rolls_back_project_if_path_insert_fails(self):
        other = self.workspace.parent / "second"
        other.mkdir()
        self.r.db.execute("CREATE TEMP TRIGGER fail_path BEFORE INSERT ON project_paths "
                          "BEGIN SELECT RAISE(ABORT,'path conflict'); END")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "path conflict"):
            self.r.project(other)
        self.assertFalse(self.r.db.in_transaction)
        self.assertEqual(self.r.db.execute("SELECT count(*) FROM projects").fetchone()[0], 1)

    def test_antigravity_and_dsh_wait_on_first_write_then_close_exact_native_receipt(self):
        from agent_learning.antigravity import AntigravityAdapter
        from agent_learning.dsh import DshAdapter

        for host in ("antigravity", "dsh"):
            with self.subTest(host=host), closing(Runtime(self.home, host=host, config={})) as r:
                self.assertEqual(r.project(self.workspace), self.p)
                if host == "antigravity":
                    adapter = AntigravityAdapter(r, self.workspace)
                    event = "PreInvocation"
                    data = {"conversationId": "chat", "workspacePaths": [str(self.workspace)],
                            "invocationNum": 0, "initialNumSteps": 0, "lastUserInput": "read file"}
                    table = "antigravity_receipts"
                else:
                    adapter = DshAdapter(r, self.workspace)
                    event = "PostToolUse"
                    data = {"sessionId": "chat", "turn": 1, "name": "read", "callId": "c-1",
                            "arguments": {"file_path": "notes.md"}, "result": {"isError": False},
                            "dsh_capture_id": "163828ae-0199-426c-82cc-4bd47ca68980"}
                    table = "dsh_receipts"
                with busy_timeout(r.db, 20), self.writer(.22):
                    result = adapter.handle(event, data)
                    self.assertEqual(r.db.execute("PRAGMA busy_timeout").fetchone()[0], 20)
                self.assertFalse(r.db.in_transaction)
                self.assertEqual(adapter.handle(event, data), result)
                states = r.db.execute(f"SELECT state FROM {table} WHERE project=? AND conversation=?",
                                      (self.p, r.host_conversation("chat")))
                self.assertEqual([row[0] for row in states], ["complete"])
                if host == "dsh":
                    self.assertEqual(result["dsh_capture_ack"], data["dsh_capture_id"])
                else:
                    self.assertIn("context_handle", str(result))

    def test_post_commit_contention_preserves_execution_guard_and_omits_context(self):
        for enforce in (False, True):
            self.r.config["enforce_task_policy"] = enforce
            event = self.event(operation=str(enforce), tool_name="mcp__agent_learning__learning_status")
            with patch.object(self.r, "_context", side_effect=sqlite3.OperationalError(
                    "database is locked: private")) as context:
                answer = self.r.handle_hook(event)
                context.assert_called_once()
            if enforce:
                output = answer["hookSpecificOutput"]
                self.assertEqual(output["permissionDecision"], "deny")
                message = output["permissionDecisionReason"]
            else:
                message = answer["systemMessage"]
            self.assertIn("[event_recorded] (PreToolUse/context/database_busy)", message)
            self.assertNotIn("private", message)
            self.assertNotIn("additionalContext", str(answer))
            self.assertEqual(self.count("PreToolUse"), 1 + int(enforce))
        with patch.object(self.r, "_context", side_effect=sqlite3.OperationalError("no such table")):
            with self.assertRaises(sqlite3.OperationalError):
                self.r.handle_hook(self.event(operation="error", tool_name="mcp__agent_learning__learning_status"))

    def test_warm_context_snapshot_allows_another_writer_and_keeps_final_check(self):
        self.r.handle_hook(self.event())
        for agent in (None, "child"):
            with self.r.transaction():
                self.r._ensure_context(self.p, "thread", agent)
            with self.writer(), busy_timeout(self.r.db, 20):
                with self.r._recall_snapshot(self.p, "thread", agent, reuse=True) as state:
                    self.assertEqual(state[2], (self.p, "thread", agent) if agent else (self.p, "thread"))
                self.assertFalse(self.r.db.in_transaction)
                with self.assertRaises(sqlite3.OperationalError) as caught:
                    self.r._context(self.p, "thread", agent_id=agent, tool_only=True, workspace=self.workspace)
                self.assertTrue(is_busy_error(caught.exception))
                self.assertFalse(self.r.db.in_transaction)

    def test_new_records_skip_fts_delete_and_pending_repair_clears_once(self):
        statements = []
        self.r.db.set_trace_callback(statements.append)
        self.addCleanup(self.r.db.set_trace_callback, None)
        event = {"hook_event_name": "UserPromptSubmit", "session_id": "thread", "cwd": str(self.workspace),
                 "prompt": "inspect the parser " * 600, "turn_id": "long"}
        self.r.handle_hook(event)
        def deletions():
            return sum(q.startswith("DELETE FROM work_memory_fts ") for q in statements)
        self.assertEqual(deletions(), 0)
        count = self.r.db.execute("SELECT COUNT(*) FROM work_memory_fts WHERE project=?", (self.p,)).fetchone()[0]
        self.assertGreater(count, 2)
        self.r.db.execute("INSERT INTO work_index_pending SELECT project,id FROM work_memories WHERE project=?",
                          (self.p,))
        with patch.object(self.r, "_work_index", side_effect=sqlite3.OperationalError("interrupted")):
            with self.assertRaises(sqlite3.OperationalError):
                self.r._work_repair_index(self.p)
        self.assertEqual(self.r.db.execute("SELECT count(*) FROM work_memory_fts").fetchone()[0], count)
        self.assertEqual(self.r.db.execute("SELECT count(*) FROM work_index_pending").fetchone()[0], count)
        statements.clear()
        with self.r.transaction():
            self.assertEqual(self.r._work_repair_index(self.p), count)
        self.assertEqual(deletions(), 1)
        self.assertEqual(tuple(self.r.db.execute("SELECT count(*),count(DISTINCT id) FROM work_memory_fts "
                                                "WHERE project=?", (self.p,)).fetchone()), (count, count))

    def test_existing_store_installs_phase_indexes_then_reopens_under_writer(self):
        indexes = ("problems_task_scope", "work_summary_problem", "deliveries_problem")
        for name in indexes:
            self.r.db.execute("DROP INDEX " + name)
        self.r.close()
        self.open_runtime()
        query = ("SELECT p.id FROM problems p WHERE p.project=? AND p.conversation=? AND p.task_id=? "
                 "AND p.task_revision=? AND NOT EXISTS(SELECT 1 FROM work_summary_links w WHERE w.problem_id=p.id) "
                 "AND NOT EXISTS(SELECT 1 FROM deliveries d WHERE d.problem_id=p.id)")
        plan = " ".join(row[3] for row in self.r.db.execute("EXPLAIN QUERY PLAN " + query,
                                                          (self.p, "thread", "task", 1)))
        for name in indexes:
            self.assertIn(name, plan)
        with self.writer():
            with closing(Runtime(self.home, config={})) as other:
                self.assertEqual(other.db.total_changes, 0)
