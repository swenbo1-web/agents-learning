"""Stop handoff survives the gap before a finite local scheduler starts."""
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

from agent_learning.phase_review import configure, policy
from agent_learning.runtime import ContractError, Runtime
from tests import test_phase_host_integration as fixtures


class SchedulerWakeup1452Tests(unittest.TestCase):
    runtime = fixtures.PhaseHostIntegrationTests.runtime
    host_events = fixtures.PhaseHostIntegrationTests.host_events
    deliver = fixtures.PhaseHostIntegrationTests.deliver

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="wake1452-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.workspace = self.root / "project"
        self.workspace.mkdir()
        self.addCleanup(patch.stopall)
        patch.dict(os.environ, {"ALP_DSH_REVIEW_PROFILE": ""}).start()
        self.launches = []

    def start(self, host="codex"):
        r, p = self.runtime(host)
        configure(r, p, {"mode": "phase", "every_phases": 1}, 0)
        send, c = self.host_events(r)
        send("start", turn=0)
        r.task_update(p, c, "Preserve the sourced reusable project constraint", new_task=True)
        send("prompt", turn=1, text="Use explicit reusable project conventions")
        self.deliver(r, p, c)
        r.config["scheduler"]["enabled"] = True
        spawn = patch.object(r, "_launch_scheduler").start()
        return r, p, send, c, spawn

    def interrupt_before_wake(self, r, send):
        with patch.object(r, "scheduler_wake", side_effect=KeyboardInterrupt("before wake transaction")):
            with self.assertRaises(KeyboardInterrupt):
                send("stop", turn=1, text="Delivered a reusable project constraint")

    def intent(self, r, p):
        return r.db.execute("SELECT * FROM scheduler_wake_requests WHERE project=? AND host_scope=?",
                            (p, r._session_scope())).fetchone()

    def test_stop_commits_stage_without_preparing_inside_sync_hook(self):
        r, p, send, c, spawn = self.start()
        with patch("agent_learning.phase_review.prepare", side_effect=AssertionError("expensive synchronous scan")):
            self.interrupt_before_wake(r, send)
        phase = r.db.execute("SELECT state,event_id FROM review_phases WHERE project=?", (p,)).fetchone()
        self.assertEqual(phase["state"], "awaiting_stop")
        self.assertIsNone(phase["event_id"])
        self.assertIsNotNone(self.intent(r, p))
        self.assertEqual(r.db.execute("SELECT COUNT(*) FROM phase_review_batches").fetchone()[0], 0)
        spawn.assert_not_called()

    def test_codex_and_dsh_wake_before_capture_and_recover_the_original_delivery(self):
        for host in ("codex", "dsh"):
            with self.subTest(host=host):
                r, p, send, c, spawn = self.start(host)

                def cut_off_capture(*args, **kwargs):
                    spawn.assert_called_once()
                    raise KeyboardInterrupt("host ran out of Hook time during delivery capture")

                public_text = "Delivered the sourced convention with verified examples"
                with patch.object(r, "_capture_delivery", side_effect=cut_off_capture), \
                     patch.object(r, "_scheduler_refresh", side_effect=AssertionError("sync scan")), \
                     self.assertRaises(KeyboardInterrupt):
                    send("stop", turn=1, text=public_text)

                runner = Runtime(r.home, host=host, config=r.config)
                self.addCleanup(runner.close)
                request = self.intent(runner, p)
                self.assertEqual(request["attempts"], 1)
                event = request["event_id"]
                self.assertEqual(runner.db.execute("SELECT type FROM events WHERE id=?", (event,)).fetchone()[0], "Stop")
                self.assertEqual(runner.db.execute("SELECT event_id FROM phase_seal_requests WHERE project=?",
                                                   (p,)).fetchone()[0], event)
                self.assertEqual(runner.db.execute("SELECT COUNT(*) FROM delivery_rounds").fetchone()[0], 0)
                with runner.transaction():
                    runner._scheduler_refresh(p, runner._scheduler_config(), acknowledge_wakeups=True)
                self.assertIsNone(self.intent(runner, p))
                rounds = runner.db.execute("SELECT event_id FROM delivery_rounds WHERE project=?", (p,)).fetchall()
                self.assertEqual([row[0] for row in rounds], [event])
                self.assertEqual(runner.db.execute("SELECT COUNT(*) FROM phase_review_batches").fetchone()[0], 1)
                self.assertEqual(runner.db.execute("SELECT COUNT(*) FROM admin_calls").fetchone()[0], 0)

    def test_worker_can_seal_before_hook_projects_without_duplicating_delivery(self):
        r, p, send, c, spawn = self.start()
        runner = Runtime(r.home, config=r.config)
        self.addCleanup(runner.close)

        def run_local_refresh(workspace, token):
            with runner.transaction():
                runner._scheduler_refresh(p, runner._scheduler_config(), acknowledge_wakeups=True)
            self.assertIsNotNone(runner.db.execute("SELECT 1 FROM delivery_rounds").fetchone())
            self.assertIsNone(self.intent(runner, p))

        spawn.side_effect = run_local_refresh
        for _ in range(2):
            send("stop", turn=1, text="Delivered the sourced convention with verified examples")
        spawn.assert_called_once()
        for table in ("delivery_rounds", "review_phases", "phase_review_batches"):
            self.assertEqual(runner.db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 1)
        self.assertEqual(runner.db.execute("SELECT COUNT(*) FROM admin_calls").fetchone()[0], 0)

    def test_antigravity_commits_receipt_and_wakes_before_capture(self):
        r, p, send, c, spawn = self.start("antigravity")
        original = "This original complete delivery preserves the project's documented source boundaries."
        runner = Runtime(r.home, host="antigravity", config=r.config)
        self.addCleanup(runner.close)

        def interrupt(*args, **kwargs):
            spawn.assert_called_once()
            receipt = runner.db.execute("SELECT state FROM antigravity_receipts WHERE conversation=? AND kind='Stop'",
                                        (c,)).fetchone()
            self.assertEqual(receipt[0], "complete")
            raise KeyboardInterrupt("host stopped during derived capture")

        with patch.object(r, "_capture_delivery", side_effect=interrupt), self.assertRaises(KeyboardInterrupt):
            send("stop", turn=1, text=original)
        stop = self.intent(runner, p)["event_id"]
        self.assertEqual(self.intent(runner, p)["attempts"], 1)
        self.assertEqual(runner.db.execute("SELECT event_id FROM phase_seal_requests WHERE project=?",
                                           (p,)).fetchone()[0], stop)
        send("stop", turn=1, text="A replay with different text must not replace the original body.")
        spawn.assert_called_once()
        with runner.transaction():
            runner._scheduler_refresh(p, runner._scheduler_config(), acknowledge_wakeups=True)
        batch = runner.db.execute("SELECT packet FROM phase_review_batches WHERE project=?", (p,)).fetchall()
        self.assertEqual(len(batch), 1)
        self.assertIn(original, batch[0]["packet"])
        self.assertEqual(runner.db.execute("SELECT event_id FROM delivery_rounds WHERE project=?", (p,)).fetchone()[0], stop)
        self.assertIsNone(self.intent(runner, p))

    def test_antigravity_pending_delivery_accepts_only_the_original_complete_replay(self):
        r, p, send, c, spawn = self.start("antigravity")
        original = "This complete public delivery has a fixed original source."
        with patch("agent_learning.antigravity.AntigravityAdapter._stop", side_effect=KeyboardInterrupt), \
             self.assertRaises(KeyboardInterrupt):
            send("stop", turn=1, text=original)
        send("stop", turn=1, text="Replacement text cannot prove the original source.")
        self.assertIsNone(self.intent(r, p))
        self.assertEqual(r.db.execute("SELECT COUNT(*) FROM events WHERE type='Stop'").fetchone()[0], 0)
        send("stop", turn=1, text=original)
        self.assertIsNotNone(self.intent(r, p))
        spawn.assert_called_once()
        self.assertEqual(r.db.execute("SELECT COUNT(*) FROM delivery_rounds WHERE project=?", (p,)).fetchone()[0], 1)

    def test_antigravity_later_reply_cannot_close_an_earlier_pending_delivery(self):
        r, p, send, c, spawn = self.start("antigravity")
        with patch("agent_learning.antigravity.AntigravityAdapter._stop", side_effect=KeyboardInterrupt), \
             self.assertRaises(KeyboardInterrupt):
            send("stop", turn=1, text="An original complete delivery with source evidence.")
        send("prompt", turn=2, text="Later user question in the same project")
        send("stop", turn=2, text="Later answer with unrelated source evidence.")
        self.assertEqual(r.db.execute("SELECT state FROM review_phases WHERE project=?", (p,)).fetchone()[0], "awaiting_stop")
        self.assertEqual(r.db.execute("SELECT result FROM antigravity_stop_diagnostics WHERE project=?", (p,)).fetchone()[0],
                         "public_partial")
        self.assertEqual(r.db.execute("SELECT COUNT(*) FROM delivery_rounds WHERE project=?", (p,)).fetchone()[0], 0)
        self.assertIsNone(self.intent(r, p))
        spawn.assert_not_called()

    def test_antigravity_unproven_pending_does_not_reserve_the_phase(self):
        r, p, send, c, spawn = self.start("antigravity")
        with patch("agent_learning.antigravity.AntigravityAdapter._stop", side_effect=KeyboardInterrupt), \
             self.assertRaises(KeyboardInterrupt):
            send("stop", turn=1, text="This native result is still running.", partial=True)
        send("stop", turn=2, text="This later native result is the first complete delivery.")
        self.assertIsNotNone(self.intent(r, p))
        self.assertEqual(r.db.execute("SELECT state FROM review_phases WHERE project=?", (p,)).fetchone()[0], "sealed")
        spawn.assert_called_once()

    def test_exact_stop_wake_does_not_fall_back_to_synchronous_refresh(self):
        r, p, send, c, spawn = self.start()
        self.interrupt_before_wake(r, send)
        with patch.object(r, "_scheduler_refresh", side_effect=AssertionError("sync scan")):
            self.assertFalse(r.scheduler_wake(p, event_id="different-stop"))
            self.assertEqual(self.intent(r, p)["attempts"], 0)
            event = self.intent(r, p)["event_id"]
            r.invalidate_event(p, event, "The recorded public response was erroneous")
            self.assertFalse(r.scheduler_wake(p, event_id=event))
            self.assertEqual(self.intent(r, p)["attempts"], 0)
            r.db.execute("DELETE FROM scheduler_wake_requests")
            self.assertFalse(r.scheduler_wake(p, event_id="already-acknowledged-stop"))

    def test_refresh_preserves_wake_when_the_exact_seal_must_retry(self):
        r, p, send, c, spawn = self.start()
        self.interrupt_before_wake(r, send)
        with patch("agent_learning.work_recovery.restore", side_effect=sqlite3.OperationalError("local capture failure")), \
             r.transaction():
            r._scheduler_refresh(p, r._scheduler_config(), acknowledge_wakeups=True)
        self.assertIsNotNone(self.intent(r, p))
        self.assertEqual(r.db.execute("SELECT attempts FROM phase_seal_requests").fetchone()[0], 1)
        r.db.execute("UPDATE phase_seal_requests SET next_try=0")
        with r.transaction():
            r._scheduler_refresh(p, r._scheduler_config(), acknowledge_wakeups=True)
        self.assertIsNone(self.intent(r, p))
        self.assertEqual(r.db.execute("SELECT COUNT(*) FROM phase_review_batches").fetchone()[0], 1)

    def test_refresh_hands_wake_back_to_an_older_unresolved_stop(self):
        r, p, send, c, spawn = self.start()
        self.interrupt_before_wake(r, send)
        old_event = self.intent(r, p)["event_id"]
        r.db.execute("UPDATE phase_seal_requests SET next_try=1e12 WHERE event_id=?", (old_event,))

        other, conversation = self.host_events(r, native="other-chat")
        other("start", turn=0)
        r.task_update(p, conversation, "Deliver a second independent reusable decision", new_task=True)
        other("prompt", turn=1, text="Deliver the second independently sourced project convention")
        self.deliver(r, p, conversation)
        self.interrupt_before_wake(r, other)
        newest = self.intent(r, p)["event_id"]
        self.assertNotEqual(newest, old_event)

        with r.transaction():
            r._scheduler_refresh(p, r._scheduler_config(), acknowledge_wakeups=True)
        self.assertEqual(self.intent(r, p)["event_id"], old_event)
        self.assertIsNotNone(r.db.execute("SELECT 1 FROM delivery_rounds WHERE event_id=?", (newest,)).fetchone())
        self.assertIsNone(r.db.execute("SELECT 1 FROM delivery_rounds WHERE event_id=?", (old_event,)).fetchone())

    def test_legacy_mode_pauses_existing_phase_wake(self):
        r, p, send, c, spawn = self.start()
        self.interrupt_before_wake(r, send)
        version = policy(r, p)["version"]
        configure(r, p, {"mode": "legacy"}, version)
        send("prompt", turn=3)
        spawn.assert_not_called()
        self.assertEqual(self.intent(r, p)["attempts"], 0)
        configure(r, p, {"mode": "phase"}, policy(r, p)["version"])
        send("prompt", turn=4)
        spawn.assert_called_once()

    def test_reopen_prompt_recovers_once_without_sync_queue_scan(self):
        r, p, send, c, spawn = self.start()
        self.interrupt_before_wake(r, send)
        home, config = r.home, r.config
        r.close()
        reopened = Runtime(home, config=config)
        self.addCleanup(reopened.close)
        with patch.object(reopened, "_launch_scheduler") as launch, \
             patch.object(reopened, "_scheduler_refresh", side_effect=AssertionError("sync scan")), \
             patch.object(reopened, "_scheduler_recover", side_effect=AssertionError("sync global recovery")):
            raw = {"hook_event_name": "UserPromptSubmit", "session_id": c, "cwd": str(self.workspace),
                   "prompt": "Continue the next project stage", "turn_id": "3"}
            reopened.handle_hook(raw)
            reopened.handle_hook(raw)
        launch.assert_called_once()
        self.assertEqual(self.intent(reopened, p)["attempts"], 1)
        self.assertEqual(reopened.db.execute("SELECT COUNT(*) FROM admin_calls").fetchone()[0], 0)

    def test_launch_failure_retains_hint_with_bounded_retry(self):
        r, p, send, c, spawn = self.start()
        spawn.side_effect = OSError("offline launcher unavailable")
        send("stop", turn=1, text="Delivered a sourced project convention")
        self.assertEqual(self.intent(r, p)["attempts"], 1)
        self.assertIsNone(r.db.execute("SELECT 1 FROM scheduler_worker").fetchone())
        for turn in range(3, 10):
            send("prompt", turn=turn, text="Continue the project stage")
        self.assertEqual(spawn.call_count, 1)
        r.db.execute("UPDATE scheduler_wake_requests SET next_try=0")
        spawn.side_effect = None
        send("prompt", turn=11, text="Continue with explicit project boundaries")
        self.assertEqual(spawn.call_count, 2)
        self.assertEqual(self.intent(r, p)["attempts"], 2)

    def test_worker_reservation_cannot_ack_or_duplicate_a_launch(self):
        r, p, send, c, spawn = self.start()
        self.interrupt_before_wake(r, send)
        first = r.claim_scheduler_worker()
        before = self.intent(r, p)["next_try"]
        send("prompt", turn=3)
        spawn.assert_not_called()
        self.assertIsNotNone(self.intent(r, p))
        self.assertEqual(self.intent(r, p)["attempts"], 0)
        self.assertEqual(self.intent(r, p)["next_try"], before)
        r.db.execute("UPDATE scheduler_worker SET lease_until=0")
        r.db.execute("UPDATE scheduler_wake_requests SET next_try=0")
        send("prompt", turn=4)
        spawn.assert_called_once()
        self.assertNotEqual(first, r.db.execute("SELECT token FROM scheduler_worker").fetchone()[0])
        self.assertIsNotNone(self.intent(r, p))

    def test_unacknowledged_worker_expires_at_first_wake_retry_across_hosts(self):
        for host in ("codex", "dsh", "antigravity"):
            with self.subTest(host=host):
                r, p, send, _, spawn = self.start(host)
                r.config["scheduler"].update(max_tick_seconds=600, max_run_seconds=3600)
                with patch("time.time", return_value=time.time()) as clock:
                    send("stop", turn=1, text="Delivered the original project convention")
                    spawn.assert_called_once()
                    first = spawn.call_args.args[1]
                    request = self.intent(r, p)
                    self.assertEqual(request["next_try"], clock.return_value + 30)
                    self.assertEqual(r.scheduler_status(p)["worker"]["lease_until"], request["next_try"])
                    clock.return_value += 29
                    send("prompt", turn=2)
                    spawn.assert_called_once()
                    clock.return_value += 1
                    send("prompt", turn=3)
                    self.assertEqual(spawn.call_count, 2)
                    second = spawn.call_args.args[1]
                    self.assertNotEqual(first, second)
                    self.assertEqual(self.intent(r, p)["event_id"], request["event_id"])
                    self.assertEqual(self.intent(r, p)["next_try"], clock.return_value + 60)
                    with self.assertRaises(ContractError):
                        r.scheduler_run(worker_token=first)
                    clock.return_value += 29
                    r._scheduler_start_worker(second, 180)
                    self.assertEqual(r.scheduler_status(p)["worker"]["lease_until"], clock.return_value + 210)
                    clock.return_value += 61
                    send("prompt", turn=4)
                    self.assertEqual(spawn.call_count, 2)
                    self.assertTrue(r._scheduler_worker_valid(second, r.host_epoch()))
                    self.assertEqual(r.db.execute("SELECT COUNT(*) FROM admin_calls").fetchone()[0], 0)

    def test_empty_session_probe_does_not_take_another_projects_stop_reservation(self):
        r, p, send, _, spawn = self.start()
        idle = self.root / "idle"
        idle.mkdir()
        other = r.project(idle)
        r.config["scheduler"]["auto_release"] = True
        with patch.object(r, "_launch_background") as probe:
            r.handle_hook({"hook_event_name": "SessionStart", "session_id": "idle",
                           "cwd": str(idle), "source": "resume"})
        probe.assert_called_once()
        self.assertIn("--check-wake", probe.call_args.args[2])
        self.assertIsNone(r.scheduler_status(other)["worker"])
        send("stop", turn=1, text="Delivered the original project convention")
        spawn.assert_called_once()
        self.assertEqual(self.intent(r, p)["attempts"], 1)
        with patch.object(r, "_scheduler_wake_due", return_value=False):
            self.assertEqual(r.scheduler_run(_wake_project=other, _wake_epoch=r.host_epoch())["status"], "idle")
        self.assertEqual(r.db.execute("SELECT token FROM scheduler_worker").fetchone()[0], spawn.call_args.args[1])
        self.assertEqual(r.db.execute("SELECT COUNT(*) FROM admin_calls").fetchone()[0], 0)

    def test_old_unacknowledged_lease_cannot_keep_a_worker_or_block_the_wake(self):
        r, p, send, _, spawn = self.start()
        with patch("time.time", return_value=time.time()) as clock:
            send("stop", turn=1, text="Delivered the original project convention")
            abandoned = spawn.call_args.args[1]
            r.db.execute("UPDATE scheduler_worker SET lease_until=created+210")
            clock.return_value += 31
            changes = r.db.total_changes
            status = r.scheduler_status(p)
            self.assertEqual(status["pending_wakeups"][0]["state"], "wake_pending")
            self.assertLessEqual(status["worker"]["lease_until"], clock.return_value)
            self.assertEqual(r.db.total_changes, changes)
            with self.assertRaises(ContractError):
                r._scheduler_start_worker(abandoned, 180)
            send("prompt", turn=2)
            self.assertEqual(spawn.call_count, 2)
            self.assertNotEqual(spawn.call_args.args[1], abandoned)

    def test_refresh_acknowledgement_rolls_back_with_derived_jobs(self):
        r, p, send, c, spawn = self.start()
        self.interrupt_before_wake(r, send)
        with patch.object(r, "_scheduler_release_state", side_effect=sqlite3.OperationalError("local refresh failure")):
            with self.assertRaises(sqlite3.OperationalError), r.transaction():
                r._scheduler_refresh(p, r._scheduler_config(), acknowledge_wakeups=True)
        self.assertIsNotNone(self.intent(r, p))
        with r.transaction():
            r._scheduler_refresh(p, r._scheduler_config(), acknowledge_wakeups=True)
        self.assertIsNone(self.intent(r, p))
        self.assertIsNotNone(r.db.execute("SELECT 1 FROM phase_review_batches").fetchone())
        self.assertEqual(r.db.execute("SELECT COUNT(*) FROM admin_calls").fetchone()[0], 0)

    def test_native_hosts_recover_next_prompt_in_their_own_scope(self):
        for host in ("dsh", "antigravity"):
            with self.subTest(host=host):
                r, p, send, c, spawn = self.start(host)
                # Adapter handling catches local wake failures, while keeping
                # its original public Stop/trajectory receipt complete.
                with patch.object(r, "scheduler_wake", side_effect=OSError("local wake interrupted")):
                    send("stop", turn=1, text="Delivered a sourced project convention")
                self.assertIsNotNone(self.intent(r, p))
                with patch.object(r, "_scheduler_refresh", side_effect=AssertionError("sync scan")):
                    send("prompt", turn=3)
                spawn.assert_called_once()
                self.assertEqual(r.db.execute("SELECT COUNT(*) FROM admin_calls").fetchone()[0], 0)

    def test_disabled_configuration_and_old_account_never_consume_hint(self):
        from agent_learning.scheduler_wakeup import pending
        r, p, send, c, spawn = self.start()
        self.interrupt_before_wake(r, send)
        r.config["scheduler"]["enabled"] = False
        send("prompt", turn=3)
        self.assertIsNone(pending(r, p))
        r.config["scheduler"]["enabled"] = True
        r.admin_configure(p, False)
        send("prompt", turn=4)
        self.assertIsNone(pending(r, p))
        self.assertEqual(r.scheduler_status(p)["pending_wakeups"][0]["state"], "paused")
        r.admin_configure(p, True)
        r.scope_account_changed("wake-account-changed")
        send("prompt", turn=5)
        self.assertIsNone(pending(r, p))
        self.assertEqual(r.scheduler_status(p)["pending_wakeups"], [])
        spawn.assert_not_called()

    def test_foreign_host_cannot_borrow_intent_and_status_is_read_only(self):
        from agent_learning.scheduler_wakeup import pending
        r, p, send, c, spawn = self.start()
        self.interrupt_before_wake(r, send)
        other = Runtime(r.home, host="dsh", config=r.config)
        self.addCleanup(other.close)
        self.assertIsNone(pending(other, p))
        changes = r.db.total_changes
        with patch.object(r, "admin_effective_config", side_effect=AssertionError("no executor resolution")):
            state = r.scheduler_status(p)
        self.assertEqual(r.db.total_changes, changes)
        self.assertEqual(len(state["pending_wakeups"]), 1)
        self.assertEqual(state["pending_wakeups"][0]["state"], "wake_pending")
        self.assertIsNone(state["worker"])

    def test_protected_model_failure_is_not_unlocked_by_local_resume(self):
        r, p, send, c, spawn = self.start()
        self.interrupt_before_wake(r, send)
        r.db.execute("INSERT INTO admin_calls(id,project,problem,revision,day,state,created,retry_allowed) "
                     "VALUES('protected',?,'old-problem',1,'2026-01-01','failed',1,0)", (p,))
        send("prompt", turn=3)
        row = r.db.execute("SELECT state,retry_allowed FROM admin_calls WHERE id='protected'").fetchone()
        self.assertEqual(tuple(row), ("failed", 0))
        self.assertEqual(r.db.execute("SELECT COUNT(*) FROM admin_calls").fetchone()[0], 1)

    def test_hint_registration_failure_preserves_original_stop_and_public_text(self):
        r, p, send, c, spawn = self.start()
        with patch("agent_learning.scheduler_wakeup.request", side_effect=sqlite3.OperationalError("derived hint unavailable")), \
             patch.object(r, "scheduler_wake", side_effect=OSError("no local worker")):
            send("stop", turn=1, text="A complete public delivery remains available")
        event = r.db.execute("SELECT payload FROM events WHERE project=? AND conversation=? AND type='Stop'",
                             (p, c)).fetchone()
        self.assertIn("A complete public delivery remains available", event[0])
        self.assertEqual(r.db.execute("SELECT state FROM review_phases").fetchone()[0], "sealed")
        self.assertIsNone(self.intent(r, p))
        self.assertIsNotNone(r.db.execute("SELECT 1 FROM work_memories WHERE project=? AND conversation=? "
            "AND json_extract(body,'$.type')='public_summary'", (p, c)).fetchone())

    def test_missing_seal_request_keeps_full_public_text_before_waking(self):
        r, p, send, c, spawn = self.start()
        tail = "Original final constraint must stay with this delivery."

        def assert_captured_before_wake(workspace, token):
            self.assertIsNotNone(r.db.execute("SELECT 1 FROM delivery_rounds WHERE project=?", (p,)).fetchone())
            self.assertIsNotNone(r.db.execute("SELECT 1 FROM events WHERE project=? AND type='PublicMessageSegment' "
                                               "AND instr(payload,?)>0", (p, tail)).fetchone())

        spawn.side_effect = assert_captured_before_wake
        with patch("agent_learning.phase_seal_recovery.request", side_effect=sqlite3.OperationalError("seal unavailable")):
            send("stop", turn=1, text=("Details matching the documented contract.\n" * 850) + tail)
        spawn.assert_called_once()

    def test_schema25_reopen_installs_missing_derived_wake_table(self):
        r, p, send, c, spawn = self.start()
        self.assertEqual(r.db.execute("PRAGMA user_version").fetchone()[0], 27)
        r.db.execute("DROP TABLE scheduler_wake_requests")
        # Previous-version receipts must not claim new derived storage exists.
        r.db.execute("UPDATE runtime_storage_receipt SET signature='1.4.51:schema25:old-startup'")
        home, config = r.home, r.config
        r.close()
        reopened = Runtime(home, config=config)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.db.execute("PRAGMA user_version").fetchone()[0], 27)
        self.assertIsNotNone(reopened.db.execute("SELECT 1 FROM sqlite_master WHERE name='scheduler_wake_requests'").fetchone())
        self.assertIsNotNone(reopened.task(p, c))

    def test_foreign_sync_refresh_cannot_ack_hint_behind_unstarted_worker(self):
        r, p, send, c, spawn = self.start("antigravity")
        r.admin_configure(p, True, provider="host", model_mode="first")
        with patch.object(r, "scheduler_wake", side_effect=OSError("wake interrupted after capture")):
            send("stop", turn=1, text="Delivered a reusable sourced project convention")
        self.assertIsNotNone(self.intent(r, p))
        other = Runtime(r.home, host="codex", config=r.config)
        self.addCleanup(other.close)
        other.admin_configure(p, False)
        # Codex has no hint of its own. Its synchronous refresh still visits
        # the enabled AG queue, but cannot acknowledge AG's handoff.
        token = other.claim_scheduler_worker()
        self.assertIsNotNone(token)
        other.scheduler_wake(p)
        self.assertIsNotNone(self.intent(r, p))
        self.assertIsNotNone(r.db.execute("SELECT 1 FROM phase_review_batches").fetchone())
        self.assertEqual(r.db.execute("SELECT state FROM scheduler_worker").fetchone()[0], "reserved")
        send("prompt", turn=3)
        spawn.assert_not_called()
        self.assertIsNotNone(self.intent(r, p))
        r.db.execute("UPDATE scheduler_worker SET lease_until=0")
        send("prompt", turn=4)
        spawn.assert_called_once()
        self.assertIsNotNone(self.intent(r, p))
        self.assertNotEqual(token, r.db.execute("SELECT token FROM scheduler_worker").fetchone()[0])


if __name__ == "__main__":
    unittest.main()
