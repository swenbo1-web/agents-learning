"""Real WAL writer contention in an isolated home. No Codex, network or model."""
from contextlib import closing, contextmanager
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from agent_learning import codex_receipts as receipts
from agent_learning.quality_inspection import inspect_quality
from agent_learning.runtime import ContractError, Runtime, digest


class CodexReceiptTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "home"
        self.workspace = Path(tmp.name) / "workspace"
        self.workspace.mkdir()
        self.journal = self.home / receipts.JOURNAL
        self.binding = {"workspace": str(self.workspace), "receipt_digest": digest("pinned")}
        self.open()
        self.p = self.r.project(self.workspace)
        self.r.register_context(self.p, "thread")
        self.task = self.r.task_update(self.p, "thread", "work")
        wait = patch("agent_learning.sqlite_policy._HOOK_WRITE_MS", 35)
        wait.start()
        self.addCleanup(wait.stop)

    def open(self):
        self.r = Runtime(self.home, config={})
        self.addCleanup(self.r.close)

    @contextmanager
    def writer(self):
        with closing(sqlite3.connect(self.home / "runtime.sqlite3", check_same_thread=False)) as db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    def emit(self, kind="PreToolUse", key="first", **extra):
        event = dict(cwd=str(self.workspace), session_id="thread", hook_event_name=kind)
        if kind in ("PreToolUse", "PostToolUse"):
            event.update(tool_use_id=key, tool_name="Bash", tool_input={"command": "private command", "token": "secret"})
        if kind == "PostToolUse":
            event["tool_response"] = {"exit_code": 0, "stdout": "private output"}
        return self.r.handle_hook({**event, **extra}, _project_binding=self.binding, context_delivery=False)

    def stage(self, *args, **kwargs):
        result = self.emit(*args, **kwargs)
        self.assertIn("receipt_staged", result["systemMessage"])
        self.assertNotIn("hookSpecificOutput", result)
        self.assertFalse(self.r.db.in_transaction)

    def count(self):
        with closing(sqlite3.connect(self.journal.as_uri() + "?mode=ro", uri=True)) as db:
            return db.execute("SELECT count(*) FROM pending").fetchone()[0]

    def history(self, key="first", agent=None):
        op = digest(["thread", agent, key] if agent else ["thread", key])
        return self.r.db.execute("SELECT * FROM events WHERE operation=? ORDER BY rowid", (op,)).fetchall()

    def test_busy_pair_is_private_bounded_durable_and_never_becomes_proof(self):
        with self.writer():
            for _ in range(2):
                self.stage()
                self.stage("PostToolUse")
        self.assertFalse(self.history())
        self.assertEqual(self.count(), 2)
        for raw in (b"private", b"secret", b"thread", b"first", b"exit_code"):
            self.assertNotIn(raw, self.journal.read_bytes())
        self.r.close()
        self.open()
        self.emit("SessionStart", source="compact")
        self.assertEqual(self.count(), 0)
        rows = self.history()
        self.assertEqual([x["type"] for x in rows], ["PreToolUse", "PostToolUse"])
        for row in rows:
            self.assertEqual(row["task_id"], self.task["id"])
            self.assertEqual(row["outcome"], "unknown")
            self.assertTrue(json.loads(row["payload"])["receipt_only"])
            self.assertIsNone(row["business_digest"])
        for table in ("problems", "admin_calls", "work_file_links", "work_memories"):
            self.assertEqual(self.r.db.execute("SELECT count(*) FROM " + table).fetchone()[0], 0)
        self.assertEqual(tuple(self.r.db.execute("SELECT decision,state,observation,conflict FROM operations").fetchone()),
                         ("observed", "unknown", "unknown", 0))
        self.emit("PostToolUse")
        self.assertEqual(self.history()[-1]["outcome"], "succeeded")
        self.emit("PostToolUse")
        self.assertEqual(len(self.history()), 3)

    def test_busy_pre_is_restored_before_live_post_and_preserves_input_conflicts(self):
        with self.writer():
            self.stage()
            self.stage(key="other")
        self.emit("PostToolUse")
        self.emit("PostToolUse", "other", tool_input={"command": "different"})
        self.assertEqual([x["outcome"] for x in self.history()], ["unknown", "succeeded"])
        self.assertEqual(self.history()[1]["task_id"], self.task["id"])
        self.assertEqual(self.history("other")[-1]["outcome"], "conflict")

    def test_minimal_pre_links_real_failure_without_becoming_case_evidence(self):
        with self.writer():
            self.stage()
        self.emit("PostToolUse", tool_response={"exit_code": 1, "stderr": "missing file"})
        pre, post = self.history()
        self.assertEqual(post["outcome"], "failed")
        self.assertTrue(json.loads(pre["payload"])["receipt_only"])
        self.assertEqual([tuple(row) for row in self.r.db.execute("SELECT event,role FROM problem_events")],
                         [(post["id"], "failure")])

    def test_no_previous_failures_skip_attempt_payload_on_success(self):
        self.emit()
        with patch.object(self.r, "_operation_attempts", side_effect=AssertionError("unnecessary input read")):
            self.emit("PostToolUse")
        self.assertEqual(self.history()[-1]["outcome"], "succeeded")

    def test_full_native_retry_wins_and_late_queued_post_cannot_downgrade_a_result(self):
        with self.writer():
            self.stage()
        self.emit()
        self.assertEqual(len(self.history()), 1)
        self.assertNotIn("receipt_only", self.history()[0]["payload"])
        with self.writer():
            self.stage("PostToolUse")
        self.emit("PostToolUse")
        self.assertEqual(len(self.history()), 2)
        with self.writer():
            self.stage("PostToolUse")
        self.emit("Stop", last_assistant_message="done")
        self.assertEqual(len(self.history()), 2)
        self.assertEqual(self.r.db.execute("SELECT state FROM operations").fetchone()[0], "succeeded")

    def test_same_agent_and_task_only_and_no_cross_checkout_recovery(self):
        self.r.register_context(self.p, "thread", "child")
        with self.writer():
            self.stage(agent_id="child")
        self.emit(key="parent")
        self.assertEqual(self.count(), 1)
        self.emit("PostToolUse", agent_id="child")
        self.assertEqual(self.count(), 0)
        self.assertIsNotNone(self.history(agent="child")[0]["assignment_id"])
        with self.writer():
            self.stage()
        self.binding["checkout"] = "different"
        self.emit("SessionStart", source="resume")
        self.assertFalse(self.history())
        self.assertEqual(self.count(), 0)

    def test_new_task_changed_account_and_revoked_release_cannot_inherit_receipt(self):
        for index in range(3):
            with self.writer():
                self.stage()
            if index == 0:
                self.r.task_update(self.p, "thread", "replacement", new_task=True)
            elif index == 1:
                self.binding["receipt_digest"] = digest("replaced")
            else:
                self.r.account_changed()
            self.emit("SessionStart", source="resume")
            self.assertFalse(self.history())
            self.assertEqual(self.count(), 0)

    def test_never_stages_denials_unknown_identity_or_errors_in_live_transaction(self):
        with self.writer():
            self.r.config["enforce_task_policy"] = True
            with self.assertRaises(sqlite3.OperationalError):
                self.emit()
            self.r.config["enforce_task_policy"] = False
            for data in ({"tool_use_id": ""}, {"session_id": "unregistered"}, {"agent_id": "unknown"}):
                with self.assertRaises(sqlite3.OperationalError):
                    self.emit(**data)
            with self.assertRaises(sqlite3.OperationalError):
                self.emit("UserPromptSubmit", prompt="do not stage")
        with patch.object(self.r, "_event", side_effect=sqlite3.OperationalError("database is locked")):
            with self.assertRaises(sqlite3.OperationalError):
                self.emit()
        self.assertFalse(self.journal.exists())

    def test_interrupt_does_not_wait_on_the_journal_or_replay_into_a_paused_task(self):
        with self.writer():
            self.stage()
        with patch.object(receipts, "_pending", side_effect=AssertionError("interrupt must not wait")):
            self.emit("Interrupt")
        self.assertEqual(self.r.task(self.p, "thread")["status"], "paused")
        self.emit("SessionStart", source="resume")
        self.assertFalse(self.history())
        self.assertEqual(self.count(), 0)

    def busy_interrupt(self, turn="private-turn"):
        from agent_learning.sqlite_policy import busy_timeout
        with busy_timeout(self.r.db, 20), self.writer():
            result = self.emit("Interrupt", turn_id=turn)
        self.assertIn("[interrupt_staged]", result["systemMessage"])
        self.assertNotIn(turn, str(result))
        self.assertNotIn(turn.encode(), self.journal.read_bytes())
        self.assertEqual(self.r.task(self.p, "thread")["status"], "active")

    def test_busy_post_and_interrupt_keep_task_boundary_and_never_infer_success(self):
        self.emit(turn_id="private-turn")
        with self.writer():
            self.stage("PostToolUse", turn_id="private-turn")
        self.busy_interrupt()
        self.busy_interrupt()
        self.assertEqual(self.count(), 2)
        self.open()
        self.emit(key="other", session_id="other")
        self.assertEqual(self.count(), 2)
        with patch.object(receipts, "_ack", side_effect=OSError("after commit")):
            self.emit("SessionStart", source="resume")
        self.assertEqual(self.count(), 2)
        self.emit(key="next")
        self.assertEqual(self.count(), 0)
        paused = self.r.task(self.p, "thread")
        self.assertEqual(paused["status"], "paused")
        self.assertEqual(paused["write_version"], self.task["write_version"] + 1)
        self.assertEqual(paused["execution_epoch"], self.task["execution_epoch"] + 1)
        self.assertEqual(self.r.db.execute("SELECT count(*) FROM events WHERE type='Interrupt'").fetchone()[0], 1)
        self.assertEqual(self.r.db.execute("SELECT count(*) FROM events WHERE type='ExecutionFence'").fetchone()[0], 1)
        self.assertEqual(self.r.db.execute("SELECT count(*) FROM admin_calls").fetchone()[0], 0)
        self.assertEqual(tuple(self.r.db.execute("SELECT state,observation FROM operations WHERE id=?",
                         (digest(["thread", "first"]),)).fetchone()), ("unknown", "unknown"))
        self.assertFalse(any(row["outcome"] == "succeeded" for row in self.history()))
        pre, post = self.history()
        self.assertEqual((pre["type"], post["type"], post["outcome"]), ("PreToolUse", "PostToolUse", "unknown"))
        self.assertTrue(json.loads(post["payload"])["receipt_only"])
        counts = inspect_quality(self.home, self.workspace)["projects"][0]["codex_writer"]["lifetime"]
        self.assertEqual((counts["receipt_recovered"], counts["interrupt_recovered"]), (1, 1))
        self.assertEqual(counts["receipt_discarded"], 0)
        self.emit("PostToolUse", turn_id="private-turn")
        self.assertEqual(self.history()[-1]["outcome"], "succeeded")
        self.assertEqual(self.r.task(self.p, "thread"), paused)

    def test_staged_interrupt_cannot_pause_replacement_or_cross_release(self):
        self.emit(turn_id="private-turn")
        self.busy_interrupt()
        replacement = self.r.task_update(self.p, "thread", "another task", new_task=True)
        self.emit(key="replacement", turn_id="private-turn")
        self.assertEqual(self.r.task(self.p, "thread"), replacement)
        self.busy_interrupt()
        self.binding["receipt_digest"] = digest("replacement release")
        self.emit(key="after-upgrade")
        self.assertEqual(self.r.task(self.p, "thread"), replacement)
        self.assertEqual(self.count(), 0)
        counts = inspect_quality(self.home, self.workspace)["projects"][0]["codex_writer"]["lifetime"]
        self.assertEqual(counts["receipt_discarded"], 2)

    def test_late_native_interrupt_cannot_pause_a_new_task_after_recovery(self):
        self.emit(turn_id="private-turn")
        self.busy_interrupt()
        self.emit("SessionStart", source="resume")
        self.assertEqual(self.r.task(self.p, "thread")["status"], "paused")
        self.check_duplicate_interrupt()

    def test_duplicate_native_interrupt_cannot_pause_a_new_task(self):
        self.emit(turn_id="private-turn")
        self.emit("Interrupt", turn_id="private-turn")
        self.check_duplicate_interrupt()

    def check_duplicate_interrupt(self):
        replacement = self.r.task_update(self.p, "thread", "new work", new_task=True)
        self.emit(key="live", turn_id="new-turn")
        self.emit("Interrupt", turn_id="private-turn")
        self.assertEqual(self.r.task(self.p, "thread"), replacement)
        self.assertEqual(self.r.db.execute("SELECT state FROM operations WHERE id=?",
                         (digest(["thread", "live"]),)).fetchone()[0], "started")
        self.emit("Interrupt", turn_id="new-turn")
        self.assertEqual(self.r.task(self.p, "thread")["status"], "paused")
        self.assertEqual(self.r.db.execute("SELECT count(*) FROM events WHERE type='Interrupt'").fetchone()[0], 2)

    def test_interrupt_rollback_does_not_ack_and_real_interrupt_takes_precedence(self):
        self.emit(turn_id="private-turn")
        self.busy_interrupt()
        with patch.object(self.r, "_work_capture_safely", side_effect=RuntimeError("abort live callback")):
            with self.assertRaises(RuntimeError):
                self.emit(key="abort")
        self.assertEqual(self.count(), 1)
        self.assertEqual(self.r.task(self.p, "thread"), self.task)
        self.emit("Interrupt", turn_id="private-turn")
        self.emit("SessionStart", source="resume")
        self.assertEqual(self.r.task(self.p, "thread")["write_version"], self.task["write_version"] + 1)
        self.assertEqual(self.count(), 0)

    def test_busy_interrupt_requires_trusted_root_turn_and_observe_mode(self):
        from agent_learning.sqlite_policy import busy_timeout
        self.emit(turn_id="current")
        with busy_timeout(self.r.db, 20), self.writer():
            for fields in ({}, {"turn_id": "wrong"}, {"turn_id": "current", "agent_id": "child"}):
                with self.assertRaises(sqlite3.OperationalError):
                    self.emit("Interrupt", **fields)
            self.r.config["enforce_task_policy"] = True
            with self.assertRaises(sqlite3.OperationalError):
                self.emit("Interrupt", turn_id="current")
        self.assertFalse(self.journal.exists())

    def test_stale_interrupt_after_intervening_activity_is_discarded(self):
        self.emit(turn_id="private-turn")
        self.busy_interrupt()
        with patch.object(receipts, "_pending", return_value=[]):
            self.emit(key="unrelated", turn_id="different")
        self.emit(key="another", turn_id="different")
        self.assertEqual(self.r.task(self.p, "thread"), self.task)
        self.assertEqual(self.count(), 0)

    def test_late_tool_result_cannot_override_the_current_phase_prompt(self):
        from agent_learning.sqlite_policy import busy_timeout
        self.emit(turn_id="old-turn")
        with patch("agent_learning.phase_review.scope", return_value="codex:default"):
            self.emit("UserPromptSubmit", turn_id="new-turn", prompt="continue")
        self.emit("PostToolUse", turn_id="old-turn")
        self.assertEqual(self.r.task(self.p, "thread"), self.task)
        with self.writer(), busy_timeout(self.r.db, 20), self.assertRaises(sqlite3.OperationalError):
            self.emit("Interrupt", turn_id="old-turn")
        self.assertFalse(self.journal.exists())
        self.emit(key="another", turn_id="new-turn")
        self.busy_interrupt("new-turn")
        self.emit("SessionStart", source="resume")
        self.assertEqual(self.r.task(self.p, "thread")["status"], "paused")

    def test_optional_tool_repair_failure_cannot_erase_a_verified_interrupt(self):
        self.emit(turn_id="private-turn")
        with self.writer():
            self.stage("PostToolUse", turn_id="private-turn")
        self.busy_interrupt()
        with patch.object(receipts, "_merge", side_effect=sqlite3.OperationalError("tool receipt unavailable")):
            self.emit("SessionStart", source="resume")
        self.assertEqual(self.r.task(self.p, "thread")["status"], "paused")
        self.assertEqual(self.count(), 0)
        self.assertEqual(len(self.history()), 1)

    def test_newer_staged_tools_and_expired_or_modified_interrupts_are_not_applied(self):
        self.emit(turn_id="private-turn")
        for sql in ("UPDATE pending SET created=0", "UPDATE pending SET body='[]'"):
            self.busy_interrupt()
            with closing(sqlite3.connect(self.journal)) as db, db:
                db.execute(sql)
            self.emit(key=sql, turn_id="private-turn")
            self.assertEqual(self.r.task(self.p, "thread"), self.task)
            self.assertEqual(self.count(), 0)
        self.busy_interrupt()
        with self.writer():
            self.stage(key="after-interrupt", turn_id="private-turn")
        self.emit("SessionStart", source="resume")
        self.assertEqual(self.r.task(self.p, "thread")["status"], "paused")
        self.assertFalse(self.history("after-interrupt"))

    def test_busy_journal_does_not_claim_an_interrupt_was_staged(self):
        from agent_learning.sqlite_policy import busy_timeout
        self.emit(turn_id="private-turn")
        with self.writer(), busy_timeout(self.r.db, 20), closing(sqlite3.connect(self.journal)) as other:
            other.execute("BEGIN IMMEDIATE")
            with self.assertRaises(sqlite3.OperationalError):
                self.emit("Interrupt", turn_id="private-turn")
        self.assertEqual(self.r.task(self.p, "thread"), self.task)

    def test_rollback_then_failure_between_commit_and_ack_is_idempotent(self):
        with self.writer():
            self.stage()
            self.stage("PostToolUse")
        with patch.object(self.r, "_event", side_effect=ValueError("rollback")):
            with self.assertRaises(ValueError):
                self.emit(key="next")
        self.assertFalse(self.history())
        self.assertEqual(self.count(), 2)
        with patch.object(receipts, "_ack", side_effect=OSError("lost ack")):
            self.emit(key="next")
        self.assertEqual(self.count(), 2)
        self.emit(key="another")
        self.assertEqual(self.count(), 0)
        self.assertEqual(len(self.history()), 2)

    def test_queue_full_expired_and_unreadable_never_hide_primary_failure(self):
        with self.writer(), patch.object(receipts, "LIMIT", 1):
            self.stage()
            with self.assertRaises(sqlite3.OperationalError):
                self.emit(key="overflow")
        with closing(sqlite3.connect(self.journal)) as db, db:
            db.execute("UPDATE pending SET created=?", (time.time() - receipts.TTL - 10,))
        self.emit(key="next")
        self.assertFalse(self.history())
        self.journal.write_bytes(b"not sqlite")
        self.emit(key="another")
        self.assertEqual(len(self.history("another")), 1)
        with self.writer(), self.assertRaises(sqlite3.OperationalError):
            self.emit()

    def test_foreign_journal_is_preserved_and_never_masks_a_lost_callback(self):
        with closing(sqlite3.connect(self.journal)) as db, db:
            db.execute("CREATE TABLE foreign_data(id TEXT PRIMARY KEY)")
            db.execute("INSERT INTO foreign_data VALUES ('untouched')")
        before = self.journal.read_bytes()
        with self.writer(), self.assertRaises(sqlite3.OperationalError):
            self.emit()
        self.emit(key="normal")
        self.assertEqual(len(self.history("normal")), 1)
        self.assertIsNone(receipts.journal_counts(self.home))
        self.assertEqual(before, self.journal.read_bytes())

    def test_slow_writer_admission_and_no_idle_journal(self):
        with self.writer() as writer, patch("agent_learning.sqlite_policy._HOOK_WRITE_MS", 1500):
            timer = threading.Timer(.22, writer.rollback)
            timer.start()
            try:
                self.emit()
            finally:
                timer.join()
        self.assertFalse(self.journal.exists())
        metrics = dict(self.r.db.execute("SELECT name,value FROM metrics WHERE project=?", (self.p,)))
        self.assertEqual(metrics["codex_writer_slow"], 1)
        self.assertGreaterEqual(metrics["codex_writer_wait_ms"], 100)
        pre = inspect_quality(self.home, self.workspace)["projects"][0]["codex_writer"]["by_hook"]["PreToolUse"]
        self.assertEqual(pre["writer_slow"], 1)
        self.assertEqual(pre["writer_wait_ms"], metrics["codex_writer_wait_ms"])

    def test_slow_transaction_breakdown_is_bounded_and_keeps_legacy_totals(self):
        self.r._metric(self.p, "codex_writer_long", 3)
        self.r._metric(self.p, "codex_writer_held_ms", 450)
        with patch.object(receipts, "SLOW_MS", 10**9):
            self.emit()
        with patch.object(receipts, "time") as clock:
            clock.monotonic.side_effect = [10., 10.003, 10.203]
            self.emit("PostToolUse")
        report = inspect_quality(self.home, self.workspace)
        self.assertEqual(report["database_changes"], 0)
        writer = report["projects"][0]["codex_writer"]
        self.assertEqual(set(writer["by_hook"]), {"PostToolUse"})
        post = writer["by_hook"]["PostToolUse"]
        self.assertEqual(post["writer_long"], 1)
        self.assertIn(post["writer_held_ms"], (199, 200))
        self.assertEqual(post["writer_slow"], 0)
        self.assertEqual(writer["lifetime"]["writer_long"], 4)
        self.assertEqual(writer["lifetime"]["writer_held_ms"], 450 + post["writer_held_ms"])
        self.assertNotIn("private", json.dumps(writer))

    def test_writer_sample_boundaries_and_quiet_fast_path(self):
        with self.r.transaction():
            changes = self.r.db.total_changes
            receipts._record_slow_writer(self.r, self.p, "Stop", 99, 99)
            self.assertEqual(self.r.db.total_changes, changes)
            receipts._record_slow_writer(self.r, self.p, "Stop", 100, 100)
            receipts._record_slow_writer(self.r, self.p, "Stop", 50, 125)
            receipts._record_slow_writer(self.r, self.p, "private-unrecognized", 110, 40)
        metrics = dict(self.r.db.execute("SELECT name,value FROM metrics WHERE project=?", (self.p,)))
        self.assertFalse(any("private" in name for name in metrics))
        writer = inspect_quality(self.home, self.workspace)["projects"][0]["codex_writer"]
        self.assertEqual(writer["by_hook"], {"Stop": {"writer_slow": 1, "writer_wait_ms": 100,
                                                    "writer_long": 2, "writer_held_ms": 225}})
        self.assertEqual(writer["lifetime"]["writer_wait_ms"], 210)

    def test_first_task_does_not_force_next_process_to_migrate_under_writer(self):
        from agent_learning.runtime_storage import storage_ready
        self.assertTrue(storage_ready(self.r))
        with self.writer(), patch.object(Runtime, "_initialize_storage", side_effect=AssertionError("cold open")):
            self.open()
            self.assertEqual(self.r.db.total_changes, 0)
            self.stage()
        self.emit("PostToolUse")
        self.assertEqual(self.history()[-1]["task_id"], self.task["id"])

    def test_primary_callback_wins_when_whole_pair_is_retried(self):
        with self.writer():
            self.stage()
            self.stage("PostToolUse")
        self.emit()
        self.emit("PostToolUse")
        rows = self.history()
        self.assertEqual([x["outcome"] for x in rows], ["unknown", "succeeded"])
        self.assertTrue(all(x["task_id"] == self.task["id"] and "receipt_only" not in x["payload"] for x in rows))
        self.assertEqual(self.count(), 0)

    def test_pending_batch_prioritizes_matching_pre_and_keeps_other_sessions_separate(self):
        with self.writer():
            for i in range(receipts.BATCH + 2):
                self.stage(key=str(i))
        self.emit(key="another", session_id="different-conversation")
        self.assertEqual(self.count(), receipts.BATCH + 2)
        last = str(receipts.BATCH + 1)
        self.emit("PostToolUse", last)
        self.assertEqual(self.history(last)[1]["task_id"], self.task["id"])
        self.assertEqual(self.count(), 2)
        self.emit("Stop", last_assistant_message="done")
        self.assertEqual(self.count(), 0)

    def test_background_and_orphan_posts_never_infer_completion_or_task(self):
        self.emit()
        self.emit("PostToolUse", tool_response={"session_id": "running"})
        with self.writer():
            self.stage("PostToolUse")
            self.stage("PostToolUse", "orphan")
        self.emit("SessionStart", source="resume")
        self.assertEqual(tuple(self.r.db.execute("SELECT state,observation FROM operations WHERE id=?",
                         (digest(["thread", "first"]),)).fetchone()), ("running", "running"))
        orphan, = self.history("orphan")
        self.assertIsNone(orphan["task_id"])
        self.assertEqual(orphan["outcome"], "unknown")

    def test_queue_tamper_and_recovery_failure_never_block_live_operations(self):
        with self.writer():
            self.stage()
        with closing(sqlite3.connect(self.journal)) as db, db:
            db.execute("UPDATE pending SET body='{}'")
        self.emit(key="live")
        self.assertFalse(self.history())
        self.assertEqual(len(self.history("live")), 1)
        with self.writer():
            self.stage()
        with patch.object(receipts, "_merge", side_effect=sqlite3.OperationalError("failed optional projection")):
            self.emit("PostToolUse", "live")
        self.assertEqual(self.history("live")[-1]["outcome"], "succeeded")
        self.assertEqual(self.count(), 1)
        self.emit(key="live2")
        self.assertEqual(len(self.history()), 1)
        self.assertEqual(self.count(), 0)

    def test_quality_report_checks_quiet_task_but_never_mutates_or_resumes_it(self):
        self.emit()
        self.emit("PostToolUse", tool_response={"session_id": "running"})
        with self.writer():
            self.stage(key="queued")
        before = self.journal.read_bytes()
        self.assertEqual(inspect_quality(self.home, self.workspace)["projects"][0]["task_continuity"]["quiet_active"], 0)
        with patch("agent_learning.quality_inspection.time.time", return_value=time.time() + 1000):
            result = inspect_quality(self.home, self.workspace)
        self.assertEqual(result["database_changes"], 0)
        self.assertEqual(before, self.journal.read_bytes())
        report = result["projects"][0]
        self.assertEqual(report["codex_writer"]["journal_rows"], 1)
        self.assertEqual(report["task_continuity"]["quiet_active"], 1)
        self.assertFalse(report["task_continuity"]["interruption_confirmed"])
        item, = report["task_continuity"]["examples"]
        self.assertEqual(item["next_action"], "check_background_tool")
        self.assertEqual(self.r.task(self.p, "thread")["status"], "active")
        self.assertNotIn("private command", json.dumps(report))
        self.emit("Stop", last_assistant_message="done")
        with patch("agent_learning.quality_inspection.time.time", return_value=time.time() + 1200):
            after = inspect_quality(self.home, self.workspace)["projects"][0]
        self.assertEqual(after["task_continuity"]["quiet_active"], 0)
        self.assertEqual(after["codex_writer"]["journal_rows"], 0)
        self.assertEqual(after["codex_writer"]["lifetime"]["receipt_recovered"], 1)

    def test_summary_and_late_post_after_stop_do_not_reopen_a_quiet_task(self):
        def quiet():
            with patch("agent_learning.quality_inspection.time.time", return_value=time.time() + 1200):
                return inspect_quality(self.home, self.workspace)["projects"][0]["task_continuity"]["quiet_active"]
        self.emit()
        self.emit("Stop", last_assistant_message="done")
        self.r.record_event(self.p, "thread", "WorkSummaryRequested", {}, task_id=self.task["id"],
                            task_revision=self.task["revision"])
        self.assertEqual(quiet(), 0)
        self.emit("PostToolUse")
        self.assertEqual(quiet(), 0)
        self.emit("UserPromptSubmit", prompt="next stage")
        self.emit(key="next")
        self.assertEqual(quiet(), 1)

    def test_unfinished_task_inspection_and_explicit_recovery_enforce_versions(self):
        self.emit()
        with patch("agent_learning.quality_inspection.time.time", return_value=time.time() + 1200):
            sample, = inspect_quality(self.home, self.workspace)["projects"][0]["task_continuity"]["examples"]
        self.assertEqual(sample["next_action"], "check_host_and_session_context")
        expected = dict(expected_task_id=sample["task_id"], expected_write_version=sample["write_version"])
        paused = self.r.task_update(self.p, "thread", "work", status="paused", **expected)
        with self.assertRaisesRegex(ContractError, "stale task write version"):
            self.r.task_update(self.p, "thread", "work", resume=True, **expected)
        expected["expected_write_version"] = paused["write_version"]
        resumed = self.r.task_update(self.p, "thread", "work", resume=True, **expected)
        self.assertEqual(resumed["status"], "active")

    def test_targetless_callbacks_do_not_resolve_roots_again_under_the_writer(self):
        from agent_learning import work_memory, workspace_links
        roots = workspace_links.file_workspace_roots
        visits = []
        def check(*args):
            visits.append(self.r.db.in_transaction)
            return roots(*args)
        with patch.object(work_memory, "file_workspace_roots", check), patch.object(workspace_links, "file_workspace_roots", check):
            self.emit(tool_input={"command": "git status"})
            self.emit("PostToolUse", tool_input={"command": "git status"})
        self.assertNotIn(True, visits)
        observations = list(self.r.db.execute("SELECT target_count,reasons FROM work_file_observations"))
        self.assertEqual(len(observations), 2)
        for count, reasons in observations:
            self.assertEqual(count, 0)
            self.assertEqual(json.loads(reasons), {"unsupported_arguments": 1})

    def test_inputless_post_still_uses_the_matching_pre_path_and_observes_the_new_size(self):
        target = self.workspace / "target.txt"
        target.write_text("first", encoding="utf-8")
        self.emit(tool_name="read", tool_input={"path": "target.txt"})
        target.write_text("new size", encoding="utf-8")
        self.emit("PostToolUse", tool_name="read", tool_input={})
        rows = self.r.db.execute("SELECT e.type,l.relative_path,l.version FROM events e JOIN work_file_links l "
                                 "ON e.project=l.project AND e.id=l.event_id ORDER BY e.rowid")
        self.assertEqual([(kind, path, json.loads(version)["size"]) for kind, path, version in rows],
                         [("PreToolUse", "target.txt", 5), ("PostToolUse", "target.txt", 8)])

    def test_long_text_callbacks_preserve_all_segments_without_resolving_file_roots_per_segment(self):
        from agent_learning import work_memory
        text = "example project evidence " * 480
        self.assertEqual(len(text), 12000)
        # UserPromptSubmit separately checks previous file exposures during
        # retrieval. Count only the projection path of the incoming records.
        project_files = self.r._work_file_projection
        visits = []
        def project(*args, **kwargs):
            with patch.object(work_memory, "file_workspace_roots", wraps=work_memory.file_workspace_roots) as roots:
                links = project_files(*args, **kwargs)
                visits.append(roots.call_count)
                return links
        with patch.object(self.r, "_work_file_projection", project):
            self.emit("UserPromptSubmit", prompt=text, turn_id="long")
            self.emit("Stop", last_assistant_message=text, turn_id="long")
        self.assertEqual(visits, [0] * 22)
        rows = self.r.db.execute("SELECT e.type,m.workspace_key=c.checkout_key AS same_checkout,"
            "json_extract(m.body,'$.public_message_id') AS parent FROM events e JOIN work_memories m "
            "ON e.id=m.event_id AND e.project=m.project JOIN work_event_checkouts c "
            "ON c.project=m.project AND c.event_id=m.event_id WHERE e.project=?", (self.p,)).fetchall()
        self.assertEqual(sum(row["type"] == "PublicMessageSegment" for row in rows), 20)
        self.assertEqual(len(rows), 22)
        self.assertEqual(len({row["parent"] for row in rows}), 2)
        self.assertTrue(all(row["same_checkout"] for row in rows))
        self.assertEqual(self.r.db.execute("SELECT count(*) FROM work_file_links").fetchone()[0], 0)

    def test_public_callback_with_structured_file_fields_keeps_the_file_projection(self):
        (self.workspace / "target.txt").write_text("test", encoding="utf-8")
        self.emit("Stop", last_assistant_message="report", tool_name="read", tool_input={"path": "target.txt"})
        self.assertEqual([r[0] for r in self.r.db.execute("SELECT relative_path FROM work_file_links")],
                         ["target.txt"])

    def test_zero_targets_after_rejected_cwd_are_rechecked_when_root_becomes_available(self):
        from agent_learning import work_file_diagnostics
        linked = self.workspace.parent / "new-root"
        linked.mkdir()
        (linked / "test.py").write_text("test", encoding="utf-8")
        self.r.project(linked)
        self.r.close()
        self.r = Runtime(self.home, config={"linked_workspaces": {self.p: [str(linked.resolve())]}})
        self.addCleanup(self.r.close)
        # Only a root already approved at startup can become available again.
        self.r.config["linked_workspaces"] = {}
        probe = work_file_diagnostics.probe_tool_files
        def bind(runtime, project, workspace, raw, capture):
            probe(runtime, project, workspace, raw, capture)
            self.assertEqual(capture.file_probe[1]["reasons"], {"outside_workspace": 1})
            runtime.config["linked_workspaces"] = {self.p: [str(linked.resolve())]}
        with patch.object(work_file_diagnostics, "probe_tool_files", bind):
            self.emit(tool_input={"command": "cat test.py", "workdir": str(linked)})
        self.assertEqual(self.r.db.execute("SELECT count(*) FROM work_file_links").fetchone()[0], 1)
        self.assertEqual(self.r.db.execute("SELECT accepted_count FROM work_file_observations").fetchone()[0], 1)

    def test_patch_file_checks_run_once_outside_writer_and_do_not_sample_recovery_time(self):
        from agent_learning import work_files
        target = self.workspace / "test.py"
        target.write_text("first", encoding="utf-8")
        visits = []
        normalize = work_files._normalize_file_target
        def probe(*args, **kwargs):
            visits.append(self.r.db.in_transaction)
            result = normalize(*args, **kwargs)
            target.write_text("changed after callback", encoding="utf-8")
            return result
        with patch.object(work_files, "_normalize_file_target", probe):
            self.emit(tool_name="apply_patch", tool_input={"input": "*** Update File: test.py"})
        self.assertEqual(visits, [False])
        link, = self.r.db.execute("SELECT version FROM work_file_links").fetchall()
        self.assertEqual(json.loads(link[0])["size"], 5)
        with self.writer():
            self.stage(key="lost", tool_name="read", tool_input={"path": "test.py"})
        self.emit(key="next")
        self.assertEqual(self.r.db.execute("SELECT count(*) FROM work_file_links").fetchone()[0], 1)

    def test_revoking_a_secondary_root_during_admission_prevents_link_reuse(self):
        from agent_learning import work_file_diagnostics
        linked = self.workspace.parent / "second"
        linked.mkdir()
        target = linked / "test.py"
        target.write_text("test", encoding="utf-8")
        self.r.project(linked)
        self.r.close()
        self.r = Runtime(self.home, config={"linked_workspaces": {self.p: [str(linked.resolve())]}})
        self.addCleanup(self.r.close)
        probe = work_file_diagnostics.probe_tool_files
        def revoke(runtime, project, workspace, raw, capture):
            probe(runtime, project, workspace, raw, capture)
            self.assertTrue(capture.file_probe[2])
            runtime.config["linked_workspaces"] = {}
        with patch.object(work_file_diagnostics, "probe_tool_files", revoke):
            self.emit(tool_name="read", tool_input={"path": str(target)})
        self.assertEqual(self.r.db.execute("SELECT count(*) FROM work_file_links").fetchone()[0], 0)
        self.assertEqual(self.r.db.execute("SELECT accepted_count FROM work_file_observations").fetchone()[0], 0)
