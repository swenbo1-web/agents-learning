"""Admission, real process acknowledgement and safe Windows launcher contracts."""
from contextlib import closing, contextmanager, ExitStack
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from agent_learning.admin import _review_window, admin_batch, admin_drain, admin_once
from agent_learning.admin_handoff import review_input_lock, submit_review_input
from agent_learning.admin_control import control_status
from agent_learning.admin_lifecycle import claim_call, mark_launch_intent, finish_call
from agent_learning.admin_providers import build_execution, dsh_sdk_launcher, executor_availability, executor_capability, resolve_command
from agent_learning.admin_queue import (background_plan, claim_dispatch, claim_dispatch_worker, dispatch_diagnostic,
    executor_backoff, record_executor_failure, release_dispatch)
from agent_learning.runtime import ContractError, Runtime
from tests.test_module6_queue import fake_reviewer


class AdminDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="alp-admin-delivery-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.workspace = self.root / "project"
        self.workspace.mkdir()
        self.home = self.root / "home"
        self.r = Runtime(self.home, config={"admin": {"enabled": True, "command": [sys.executable], "timeout_seconds": 10}})
        self.addCleanup(self.r.close)
        self.p = self.r.project(self.workspace)
        self.problem = self.r.feedback(self.p, "chat", "An observable project observation")

    def correction_fixture(self):
        event = self.r.record_event(self.p, "chat", "PostToolUse", {
            "tool_name": "fixture", "tool_response": {"exit_code": 1, "stderr": "misrecorded observation"},
        }, outcome="failed")
        with self.r.transaction():
            problem = self.r._problem(self.p, "chat", "misrecorded observation", "operation", [event["id"]])
        operator = Runtime(self.home, config={})
        self.addCleanup(operator.close)
        return event, problem, operator

    def test_correction_after_durable_launch_intent_stops_before_spawn(self):
        event, problem, operator = self.correction_fixture()
        corrected = []

        def check_deadline(*args):
            state = operator.db.execute("SELECT state FROM admin_calls WHERE problem=?", (problem["id"],)).fetchone()
            if state and state[0] == "launch_intent":
                corrected.append(operator.invalidate_event(self.p, event["id"], "wrong evidence")["status"])
            return _review_window(*args)

        with (patch("agent_learning.admin._review_window", side_effect=check_deadline),
              patch("agent_learning.admin.subprocess.Popen") as launch):
            result = admin_once(self.r, self.p, problem["id"])
        self.assertEqual(corrected, ["invalidated"])
        launch.assert_not_called()
        self.assertEqual(result["status"], "not_started")
        self.assertEqual(result["usage"]["execution"]["reason_code"], "review_context_changed")

    def test_correction_during_executor_startup_stops_before_sending_input(self):
        event, problem, operator = self.correction_fixture()
        proc = Mock(pid=123, returncode=None, stdin=None)
        proc.poll.return_value = None

        def launch(*args, **kwargs):
            operator.invalidate_event(self.p, event["id"], "wrong evidence")
            return proc

        with patch("agent_learning.admin.subprocess.Popen", side_effect=launch) as start:
            result = admin_once(self.r, self.p, problem["id"])
        start.assert_called_once()
        proc.communicate.assert_not_called()
        proc.kill.assert_called_once()
        self.assertEqual(result["status"], "failed")
        self.assertFalse(result["usage"]["execution"]["input_submission_attempted"])
        self.assertEqual(result["usage"]["execution"]["reason_code"], "review_context_changed")
        self.assertEqual(self.r.db.execute("SELECT COUNT(*) FROM candidates").fetchone()[0], 0)

    def test_correction_and_pipe_have_one_order_without_locking_other_sqlite_writes(self):
        from agent_learning.admin import _assert_review_handoff

        event, problem, _ = self.correction_fixture()
        other = self.r.project(self.root / "other-project")
        independent = self.r.record_event(other, "other", "PostToolUse", {}, outcome="failed")
        gate_reached, contention_checked = threading.Event(), threading.Event()
        transaction, checks = self.r.transaction, []
        outcomes, errors = [], []

        def correct():
            try:
                self.assertTrue(gate_reached.wait(5))
                with closing(Runtime(self.home, config={})) as operator:
                    outcomes.append(operator.invalidate_event(other, independent["id"], "unrelated correction")["status"])
                    with self.assertRaisesRegex(ContractError, "being handed off"):
                        with review_input_lock(self.home, self.p, deadline=time.monotonic()):
                            self.fail("correction acquired the lock after the guard and before the pipe")
                    contention_checked.set()
                    outcomes.append(operator.invalidate_event(self.p, event["id"], "ordered correction")["status"])
            except BaseException as exc:
                errors.append(exc)
            finally:
                contention_checked.set()

        @contextmanager
        def pause_after_guard():
            with transaction():
                yield
            if len(checks) == 3 and not gate_reached.is_set():
                gate_reached.set()
                self.assertTrue(contention_checked.wait(5))

        def guard(*args):
            _assert_review_handoff(*args)
            checks.append(True)

        reviewer = fake_reviewer("candidate")

        class Pipe:
            data = None

            def close(self):
                pass

            def write(self, data):
                self.data = data
                return len(data)

        pipe = Pipe()

        class Process(reviewer):
            stdin = pipe

            def communicate(self, data=None, timeout=None):
                worker.join(timeout=5)
                return super().communicate(pipe.data, timeout)

        worker = threading.Thread(target=correct, daemon=True)
        worker.start()
        with (patch.object(self.r, "transaction", pause_after_guard),
              patch("agent_learning.admin._assert_review_handoff", side_effect=guard),
              patch("agent_learning.admin.subprocess.Popen", side_effect=Process)):
            result = admin_once(self.r, self.p, problem["id"])
        worker.join(timeout=5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(outcomes, ["invalidated", "invalidated"])
        self.assertIn(b"misrecorded observation", pipe.data)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["usage"]["execution"]["reason_code"], "review_context_changed")
        self.assertEqual(self.r.db.execute("SELECT COUNT(*) FROM candidates").fetchone()[0], 0)

    def test_actual_reviewer_pipe_releases_lock_before_process_wait(self):
        from agent_learning import admin_handoff

        observations = []
        real_writer = admin_handoff._nonblocking_pipe_writer

        def track(fd):
            write = real_writer(fd)

            def recorded(data):
                if not observations:
                    with closing(sqlite3.connect(self.home / "runtime.sqlite3", timeout=0)) as peer:
                        with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                            peer.execute("BEGIN IMMEDIATE")
                written = write(data)
                if written:
                    observations.append((len(data), self.r.db.in_transaction))
                return written

            return recorded

        def first_write(write):
            with self.r.transaction():
                return write()

        with subprocess.Popen([sys.executable, "-B", "-c", "import sys; print(len(sys.stdin.buffer.read()))"],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) as child, ExitStack() as handoff:
            handoff.enter_context(review_input_lock(self.home, self.p))
            with patch.object(admin_handoff, "_nonblocking_pipe_writer", side_effect=track):
                submit_review_input(child, b"x" * 200000, time.monotonic() + 5, handoff.pop_all(), first_write=first_write)
            with review_input_lock(self.home, self.p, deadline=time.monotonic()):
                output, _ = child.communicate(timeout=5)
        self.assertEqual(int(output), 200000)
        self.assertEqual(observations[0], (4096, True))
        self.assertTrue(observations[1:])
        self.assertFalse(any(in_transaction for _, in_transaction in observations[1:]))

    def test_blocked_reviewer_pipe_releases_lock_at_input_timeout(self):
        with subprocess.Popen([sys.executable, "-B", "-c", "import time; time.sleep(20)"],
                              stdin=subprocess.PIPE) as child, ExitStack() as handoff:
            try:
                handoff.enter_context(review_input_lock(self.home, self.p))
                with self.assertRaises(subprocess.TimeoutExpired):
                    submit_review_input(child, b"x" * 200000, time.monotonic() + 0.2, handoff.pop_all())
                self.assertIsNone(child.poll())
                with review_input_lock(self.home, self.p, deadline=time.monotonic()):
                    pass
            finally:
                child.kill()
                child.wait(timeout=5)
            with review_input_lock(self.home, self.p):
                pass

    def test_timeout_keeps_receipt_and_stops_input_with_inherited_handles(self):
        from agent_learning import admin_providers

        self.r.config["admin"].update(timeout_seconds=2)
        started, allow_read, bytes_read = (self.root / name for name in ("started", "read", "bytes"))
        child_code = (
            "import pathlib, sys, time\n"
            "started, allow_read, bytes_read = map(pathlib.Path, sys.argv[1:])\n"
            "started.touch()\n"
            "deadline = time.monotonic() + 10\n"
            "while not allow_read.exists() and time.monotonic() < deadline: time.sleep(.01)\n"
            "staged = bytes_read.with_suffix('.part')\n"
            "staged.write_text(str(len(sys.stdin.buffer.read())), encoding='ascii')\n"
            "staged.replace(bytes_read)\n"
        )
        parent_code = (
            "import subprocess, sys, time\n"
            "subprocess.Popen([sys.executable, '-B', '-c', *sys.argv[1:]], stdin=sys.stdin.buffer)\n"
            "time.sleep(15)\n"
        )
        launch, build = subprocess.Popen, admin_providers.build_execution
        payload_size = 262144

        def start(_args, **kwargs):
            child = launch([sys.executable, "-B", "-c", parent_code, child_code,
                            str(started), str(allow_read), str(bytes_read)], **kwargs)
            self.addCleanup(child.wait, timeout=5)
            return child

        def long_input(*args, **kwargs):
            return dict(build(*args, **kwargs), stdin_data=b"x" * payload_size)

        try:
            with (patch.object(admin_providers, "build_execution", side_effect=long_input),
                  patch("agent_learning.admin.subprocess.Popen", side_effect=start)):
                result = admin_once(self.r, self.p, self.problem["id"])
            self.assertTrue(started.is_file())
            self.assertEqual(result["status"], "timeout_unknown", result)
            self.assertEqual(result["usage"]["execution"]["reason_code"], "executor_timeout")
            self.assertEqual(self.r.db.execute("SELECT state,retry_allowed FROM admin_calls").fetchone()[:],
                             ("timeout_unknown", 0))
            with review_input_lock(self.home, self.p, deadline=time.monotonic()):
                self.assertFalse(bytes_read.exists())
        finally:
            allow_read.touch()
            stop = time.monotonic() + 5
            while not bytes_read.exists() and time.monotonic() < stop:
                time.sleep(0.01)
        self.assertLess(int(bytes_read.read_text(encoding="ascii")), payload_size)

    def test_reservation_is_not_worker_running_and_is_short(self):
        token = claim_dispatch(self.r, self.p)
        self.assertTrue(token)
        status = control_status(self.r, self.p)
        self.assertFalse(status["runner"]["running"])
        self.assertEqual(status["runner"]["state"], "worker_reserved")
        self.assertLessEqual(status["diagnostic"]["next_due"], time.time() + 30)
        self.assertTrue(claim_dispatch_worker(self.r, self.p, token, 600))
        self.assertTrue(control_status(self.r, self.p)["runner"]["running"])
        self.assertEqual(dispatch_diagnostic(self.r, self.p)["phase"], "worker_claimed")
        self.assertFalse(claim_dispatch_worker(self.r, self.p, token, 600))

    def test_duplicate_drain_does_not_delete_owner_reservation(self):
        token = claim_dispatch(self.r, self.p)
        self.assertTrue(claim_dispatch_worker(self.r, self.p, token, 600))
        result = admin_drain(self.r, self.p, dispatch_token=token)
        self.assertEqual(result["status"], "dispatch_expired")
        self.assertIsNotNone(self.r.db.execute("SELECT 1 FROM admin_dispatch WHERE token=?", (token,)).fetchone())

    def test_legacy_single_batch_cannot_release_or_use_another_workers_claim(self):
        token = claim_dispatch(self.r, self.p)
        self.assertTrue(claim_dispatch_worker(self.r, self.p, token, 600))
        with patch("agent_learning.admin.admin_once") as model:
            result = admin_batch(self.r, self.p, dispatch_token=token)
        model.assert_not_called()
        self.assertEqual(result["status"], "dispatch_expired")
        self.assertIsNotNone(self.r.db.execute("SELECT 1 FROM admin_dispatch WHERE token=?", (token,)).fetchone())

    def test_disabled_single_batch_cannot_release_an_unclaimed_reservation(self):
        token = claim_dispatch(self.r, self.p)
        self.r.config["admin"]["enabled"] = False
        self.assertEqual(admin_batch(self.r, self.p, dispatch_token=token)["status"], "disabled")
        self.assertIsNotNone(self.r.db.execute("SELECT 1 FROM admin_dispatch WHERE token=?", (token,)).fetchone())

    def test_disabled_duplicate_drain_cannot_release_existing_worker(self):
        token = claim_dispatch(self.r, self.p)
        self.assertTrue(claim_dispatch_worker(self.r, self.p, token, 600))
        self.r.config["admin"]["enabled"] = False
        result = admin_drain(self.r, self.p, dispatch_token=token)
        self.assertEqual(result["status"], "disabled")
        self.assertIsNotNone(self.r.db.execute("SELECT 1 FROM admin_dispatch WHERE token=?", (token,)).fetchone())

    def test_invalid_settings_duplicate_drain_cannot_release_existing_worker(self):
        from agent_learning.runtime import ContractError
        token = claim_dispatch(self.r, self.p)
        self.assertTrue(claim_dispatch_worker(self.r, self.p, token, 600))
        self.r.config["admin"]["timeout_seconds"] = 0
        with self.assertRaises(ContractError):
            admin_drain(self.r, self.p, dispatch_token=token)
        self.assertIsNotNone(self.r.db.execute("SELECT 1 FROM admin_dispatch WHERE token=?", (token,)).fetchone())

    def test_cross_host_expired_dispatch_cannot_penalize_recovering_host(self):
        other = Runtime(self.home, config={"admin": {"enabled": True, "antigravity_command": [sys.executable]}}, host="antigravity")
        self.addCleanup(other.close)
        token = claim_dispatch(other, self.p)
        self.assertTrue(token)
        row = self.r.db.execute("SELECT host_scope FROM admin_dispatch WHERE token=?", (token,)).fetchone()
        self.assertEqual(row["host_scope"], other._session_scope())
        self.r.db.execute("UPDATE admin_dispatch SET lease_until=? WHERE token=?", (time.time() - 1, token))
        self.assertIsNotNone(claim_dispatch(self.r, self.p))
        self.assertIsNone(executor_backoff(self.r, self.p, background_plan(self.r)))
        row = self.r.db.execute("SELECT reason FROM admin_dispatch_diagnostics WHERE project=? AND host_scope=?",
                                (self.p, other._session_scope())).fetchone()
        self.assertEqual(row["reason"], "worker_ack_expired")

    def test_legacy_unknown_dispatch_scope_never_invents_executor_owner(self):
        token = claim_dispatch(self.r, self.p)
        self.r.db.execute("UPDATE admin_dispatch SET host_scope='',lease_until=? WHERE token=?", (time.time() - 1, token))
        self.assertIsNotNone(claim_dispatch(self.r, self.p))
        self.assertEqual(self.r.db.execute("SELECT COUNT(*) FROM admin_executor_failures").fetchone()[0], 0)

    def test_expired_unacknowledged_worker_records_failure_and_backoff(self):
        token = claim_dispatch(self.r, self.p)
        self.r.db.execute("UPDATE admin_dispatch SET lease_until=? WHERE token=?", (time.time() - 1, token))
        self.assertIsNone(claim_dispatch(self.r, self.p))
        self.assertIsNone(self.r.db.execute("SELECT 1 FROM admin_dispatch").fetchone())
        diagnostic = dispatch_diagnostic(self.r, self.p)
        self.assertEqual(diagnostic["reason"], "worker_launch_backoff")
        self.assertEqual(diagnostic["failure_reason"], "worker_ack_expired")
        self.assertEqual(self.r.db.execute("SELECT COUNT(*) FROM admin_calls").fetchone()[0], 0)

    def test_immediate_python_failure_releases_and_redacts(self):
        token = claim_dispatch(self.r, self.p)
        process = Mock()
        process.wait.return_value = 7
        with patch.object(self.r, "_launch_background", return_value=process):
            with self.assertRaises(ChildProcessError):
                self.r._launch_admin(self.workspace, token)
        self.assertIsNone(self.r.db.execute("SELECT 1 FROM admin_dispatch").fetchone())
        self.assertEqual(dispatch_diagnostic(self.r, self.p)["reason"], "worker_launch_backoff")
        self.assertFalse(control_status(self.r, self.p)["runner"]["running"])

    def test_python_survival_is_only_dispatch_not_model_ack(self):
        token = claim_dispatch(self.r, self.p)
        process = Mock()
        process.wait.side_effect = subprocess.TimeoutExpired("private argv", 0.05)
        with patch.object(self.r, "_launch_background", return_value=process):
            result = self.r._launch_admin(self.workspace, token)
        self.assertEqual(result["reason"], "awaiting_worker_ack")
        self.assertFalse(control_status(self.r, self.p)["runner"]["running"])

    def test_failed_model_spawn_is_free_and_retries_have_backoff(self):
        with patch("agent_learning.admin.subprocess.Popen", side_effect=PermissionError(13, "PRIVATE_TOKEN")) as launch:
            first = admin_once(self.r, self.p)
            second = admin_once(self.r, self.p)
        self.assertEqual(first["status"], "not_started")
        self.assertEqual(first["reason"], "cli_permission_denied")
        self.assertEqual(first["errno"], 13)
        self.assertEqual(second["status"], "executor_not_ready")
        self.assertEqual(second["reason"], "executor_backoff")
        self.assertEqual(launch.call_count, 1)
        status = control_status(self.r, self.p)
        self.assertEqual(status["usage"]["used_calls"], 0)
        self.assertNotIn("PRIVATE_TOKEN", json.dumps(status))

    def test_circuit_backoff_is_shared_per_executor_not_problem(self):
        plan = self.r.resolve_admin_executor(self.p, "chat")
        for _ in range(3):
            record_executor_failure(self.r, self.p, plan, "executor_launch_failed")
        self.r.feedback(self.p, "another-chat", "A second different observation")
        self.assertIsNone(claim_dispatch(self.r, self.p))
        self.assertEqual(dispatch_diagnostic(self.r, self.p)["reason"], "executor_circuit_open")
        self.assertGreater(executor_backoff(self.r, self.p, plan)["next_try"], time.time() + 890)
        self.assertEqual(self.r.db.execute("SELECT COUNT(*) FROM admin_calls").fetchone()[0], 0)

    def test_unknown_paid_call_does_not_retry(self):
        with self.r.transaction():
            claim = claim_call(self.r, self.p, self.problem["id"], 1, "fingerprint", self.r.host_epoch(), 10)
        mark_launch_intent(self.r, claim["call_id"], claim["owner"], self.r.host_epoch())
        finish_call(self.r, claim["call_id"], "timeout_unknown")
        with patch("subprocess.Popen") as process:
            self.assertIsNone(claim_dispatch(self.r, self.p))
        process.assert_not_called()
        self.assertEqual(dispatch_diagnostic(self.r, self.p)["reason"], "unknown_call_requires_review")

    def test_status_diagnostic_is_readonly_without_models(self):
        before = self.r.db.total_changes
        with patch("subprocess.Popen") as process:
            status = control_status(self.r, self.p)
        self.assertEqual(self.r.db.total_changes, before)
        self.assertEqual(status["diagnostic"]["reason"], "ready")
        process.assert_not_called()

    def test_schema16_dispatch_migration_keeps_records_and_caps_unacked(self):
        now = time.time()
        self.r.db.execute("DROP TABLE admin_dispatch")
        self.r.db.execute("CREATE TABLE admin_dispatch(project TEXT PRIMARY KEY,token TEXT NOT NULL,host_epoch INTEGER NOT NULL,lease_until REAL NOT NULL,created REAL NOT NULL)")
        self.r.db.execute("INSERT INTO admin_dispatch VALUES(?,?,?,?,?)", (self.p, "old", self.r.host_epoch(), now + 600, now))
        self.r.db.execute("DROP TABLE admin_executor_failures")
        self.r.db.execute("DROP TABLE admin_dispatch_diagnostics")
        self.r.db.execute("PRAGMA user_version=16")
        other = Runtime(self.home, config={})
        self.addCleanup(other.close)
        self.assertEqual(other.db.execute("PRAGMA user_version").fetchone()[0], 26)
        row = other.db.execute("SELECT * FROM admin_dispatch WHERE token='old'").fetchone()
        self.assertEqual(row["phase"], "reserved")
        self.assertIsNone(row["claimed_at"])
        self.assertEqual(row["host_scope"], "", "schema 16 cannot prove the original host")
        self.assertEqual(row["lease_until"], now + 30)
        self.assertEqual(other.db.execute("SELECT COUNT(*) FROM problems WHERE project=?", (self.p,)).fetchone()[0], 1)

    def test_real_isolated_python_worker_acknowledges_without_any_model_work(self):
        token = claim_dispatch(self.r, self.p)
        # No eligible work remains; the real child may acknowledge and exit,
        # but cannot launch a reviewer. All configuration and logs are temporary.
        self.r.db.execute("UPDATE problems SET status='reviewed' WHERE project=?", (self.p,))
        config = self.home / "isolated-config.json"
        config.write_text(json.dumps({"admin": {"enabled": True, "command": [sys.executable]}}), encoding="utf-8")
        original, launched = self.r._launch_background, []
        def launch(*args, **kwargs):
            process = original(*args, **kwargs)
            launched.append(process)
            return process
        with patch.dict(os.environ, {"ALP_CONFIG": str(config)}), patch.object(self.r, "_launch_background", side_effect=launch):
            self.r._launch_admin(self.workspace, token)
        self.assertEqual(len(launched), 1)
        self.assertEqual(launched[0].wait(timeout=20), 0)
        self.assertIsNone(self.r.db.execute("SELECT 1 FROM admin_dispatch WHERE token=?", (token,)).fetchone())
        self.assertEqual(self.r.db.execute("SELECT reason FROM admin_dispatch_diagnostics WHERE project=?", (self.p,)).fetchone()[0], "worker_claimed")
        self.assertEqual(self.r.db.execute("SELECT COUNT(*) FROM admin_calls").fetchone()[0], 0)


class WindowsLauncherTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="alp-windows-launcher-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.script = self.root / "node_modules" / "@provider" / "dsh" / "lib" / "bin.js"
        self.script.parent.mkdir(parents=True)
        self.script.write_text("// fake package cli", encoding="utf-8")
        self.node = self.root / "node.exe"
        self.node.write_text("test placeholder; never executed", encoding="utf-8")
        self.shim = self.root / "dsh.cmd"
        self.shim.write_text('@ECHO off\nSET "_prog=node"\n'
            'endLocal & goto #_undefined_# 2>NUL || title %COMSPEC% & "%_prog%"  "%dp0%\\node_modules\\@provider\\dsh\\lib\\bin.js" %*\n', encoding="utf-8")

    def test_npm_shim_becomes_exact_node_argv_without_shell(self):
        with patch("subprocess.Popen") as launch:
            result = resolve_command([str(self.shim)], _windows=True)
        launch.assert_not_called()
        self.assertEqual(result["args"], [str(self.node.resolve()), str(self.script.resolve())])
        self.assertEqual(result["launch_kind"], "npm_node")

    def test_unknown_shim_missing_script_and_traversal_are_refused(self):
        original = self.shim.read_text()
        for text in ('@echo off\ncall secret-credential-loader\n',
                     original.replace("node_modules\\@provider", "..\\node_modules\\@provider"),
                     original.replace("bin.js", "absent.js"),
                     original.replace(" %*", " %* & invoke-more")):
            self.shim.write_text(text)
            with self.assertRaises(ValueError):
                resolve_command([str(self.shim)], _windows=True)

    def test_windows_script_requires_explicit_interpreter(self):
        script = self.root / "reviewer.ps1"
        script.write_text("never executed", encoding="utf-8")
        with patch("subprocess.Popen") as process:
            with self.assertRaises(ValueError):
                resolve_command([str(script)], _windows=True)
        process.assert_not_called()

    def test_capability_uses_help_without_prompt_and_rejects_missing_contract(self):
        launcher = self.root / ("codex.exe" if sys.platform == "win32" else "codex")
        launcher.write_text("never executed", encoding="utf-8")
        def unsupported(args, **kwargs):
            self.assertEqual(args[-2:], ["exec", "--help"])
            self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
            self.assertNotIn("shell", kwargs)
            kwargs["stdout"].write(b"Usage: old cli without required flags")
            return Mock(returncode=0)
        with patch("agent_learning.admin_providers.subprocess.run", side_effect=unsupported) as help_call:
            result = executor_capability({"command": [str(launcher)], "provider": "codex"})
            repeated = executor_capability({"command": [str(launcher)], "provider": "codex"})
        self.assertEqual(help_call.call_count, 1)
        self.assertEqual(result, repeated)
        self.assertEqual(result["reason"], "cli_protocol_unsupported")


class DshSdkLauncherTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="alp-dsh-sdk-launcher-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.anchor = self.root / "node_modules/@deepseek-ai/dsh/lib/bin.js"
        self.anchor.parent.mkdir(parents=True)
        self.anchor.write_text("// isolated trusted CLI anchor; not executed", encoding="utf-8")
        self.node = self.root / ("node.exe" if sys.platform == "win32" else "node")
        self.node.write_text("never executed", encoding="utf-8")
        self.command = [str(self.node), str(self.anchor)]
        self.profile_file = self.root / "trusted-profile.json"
        self.profile_file.write_text(json.dumps({"version": 1, "profile_directory": str(self.root / "profiles/web"),
            "entries": [{"name": "@deepseek-ai/dsh-llm-deepseek", "config": {}}]}), encoding="utf-8")
        from agent_learning.dsh_profile import resolve_profile
        self.profile = resolve_profile(str(self.profile_file))

    def test_real_dsh_anchor_builds_fixed_tool_free_runner_and_schema_stdin(self):
        schema = self.root / "response.schema.json"
        schema.write_text(json.dumps({"type": "object", "properties": {"decision": {"type": "string"}}}), encoding="utf-8")
        with patch("subprocess.Popen") as process:
            execution = build_execution(self.command, "dsh", "provider/model", self.root, schema, self.root / "result",
                                        "Private supplied evidence", 10, selection_mode="first", dsh_profile=self.profile)
        process.assert_not_called()
        self.assertTrue(execution["command_resolved"])
        self.assertEqual(execution["args"][0], str(self.node.resolve()))
        self.assertTrue(execution["args"][1].endswith("runner.mjs"))
        self.assertEqual(execution["args"][execution["args"].index("--sdk-anchor") + 1], str(self.anchor.resolve()))
        self.assertNotIn("--agent", execution["args"])
        self.assertNotIn("Private supplied evidence", " ".join(execution["args"]))
        event = json.loads(execution["stdin_data"])
        self.assertEqual(event["response_schema"]["type"], "object")
        self.assertEqual(event["message"]["content"], "Private supplied evidence")

    def test_sdk_probe_imports_without_prompt_and_preserves_custom_protocol(self):
        def probe(args, **kwargs):
            self.assertIn("--probe", args)
            self.assertIn("--sdk-anchor", args)
            self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
            kwargs["stdout"].write(b'{"protocol":"alp-dsh-sdk-v1","ready":true}\n')
            return Mock(returncode=0)
        plan = {"provider": "dsh", "command": self.command, "dsh_profile": self.profile}
        with patch("agent_learning.admin_providers.subprocess.run", side_effect=probe) as process:
            result = executor_capability(plan)
        self.assertTrue(result["ready"])
        self.assertEqual(result["checked"], "sdk")
        process.assert_called_once()
        self.assertIsNone(dsh_sdk_launcher([sys.executable]))

    def test_missing_or_wrong_standard_dsh_package_fails_closed(self):
        bad = self.root / ("dsh.exe" if sys.platform == "win32" else "dsh")
        bad.write_text("never executed", encoding="utf-8")
        with self.assertRaises(ValueError):
            dsh_sdk_launcher([str(bad)])


if __name__ == "__main__":
    unittest.main()
