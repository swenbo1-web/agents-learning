"""Tool callbacks under SQLite contention. No host, model, or installed store."""
from contextlib import closing, contextmanager
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from agent_learning.runtime import Runtime
from agent_learning.sqlite_policy import busy_timeout, is_busy_error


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
