"""Hook 故障策略与真实入口检查；隔离数据目录，不启用宿主或模型。"""
from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
import sqlite3
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
spec = importlib.util.spec_from_file_location("alp_hook_dispatch", ROOT / "hooks/dispatch.py")
dispatch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dispatch)


class HookDispatchTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="alp hook faults ")
        self.addCleanup(self.temporary.cleanup)
        self.home = Path(self.temporary.name) / "data"
        self.home.mkdir()
        self.workspace = Path(self.temporary.name) / "workspace"
        self.workspace.mkdir()
        self.environment = os.environ.copy()
        for key in ("ALP_CONFIG", "ALP_DISABLED", "ALP_HOOK_MODE"):
            self.environment.pop(key, None)
        self.environment.update(ALP_HOME=str(self.home), PYTHONDONTWRITEBYTECODE="1")
        self.event = {
            "hook_event_name": "PreToolUse", "session_id": "hook-fault-check",
            "cwd": str(self.workspace), "tool_use_id": "call-a", "tool_name": "Bash",
            "tool_input": {"command": "example"},
        }

    def configure(self, value):
        (self.home / "config.json").write_text(json.dumps(value), encoding="utf-8")

    def invoke(self, body=None, *, arguments=None, environment=None, runtime_error=None,
               validation_error=None, response=None, buffer=None, hook_error=None):
        body = json.dumps(self.event).encode("utf-8") if body is None else body
        output = io.StringIO()
        runtime = Mock()
        runtime.config = {"enforce_task_policy": False}
        runtime.handle_hook.return_value = {} if response is None else response
        runtime.handle_hook.side_effect = hook_error
        factory = Mock(return_value=runtime, side_effect=runtime_error)
        from agent_learning import release
        validator = Mock(side_effect=validation_error)
        with patch.dict(os.environ, environment or self.environment, clear=True), \
                patch.object(dispatch.sys, "stdin", types.SimpleNamespace(buffer=buffer or io.BytesIO(body))), \
                patch.object(dispatch.sys, "stdout", output), \
                patch("agent_learning.project_admission.require_project_installation",
                      return_value={"workspace": str(self.workspace)}), \
                patch.object(release, "validate_entry", validator), \
                patch("agent_learning.runtime.Runtime", factory):
            code = dispatch.main(arguments if arguments is not None else ["--event", "PreToolUse"])
        self.assertEqual(code, 0)
        wire = output.getvalue()
        self.assertEqual(len(wire.splitlines()), 1)
        self.assertNotIn("private-fault-detail", wire)
        return json.loads(wire), runtime, factory, validator

    def assert_denied(self, result, classification):
        output = result["hookSpecificOutput"]
        self.assertEqual(output["hookEventName"], "PreToolUse")
        self.assertEqual(output["permissionDecision"], "deny")
        self.assertIn(classification, output["permissionDecisionReason"])

    def test_fixed_pretool_entry_denies_invalid_json_in_enforce_mode(self):
        result, _, factory, _ = self.invoke(
            b"{private-fault-detail", arguments=["--event", "PreToolUse", "--hook-mode", "enforce"])
        self.assert_denied(result, "input_invalid")
        factory.assert_not_called()

    def test_environment_mode_denies_decode_failure(self):
        result, _, factory, _ = self.invoke(
            b"\xff", environment=dict(self.environment, ALP_HOOK_MODE="enforce"))
        self.assert_denied(result, "input_invalid")
        factory.assert_not_called()

    def test_bounded_read_rejects_oversized_input(self):
        buffer = Mock()
        buffer.read.return_value = b"x" * (dispatch.MAX_INPUT_BYTES + 1)
        result, _, factory, _ = self.invoke(
            buffer=buffer, arguments=["--event", "PreToolUse", "--hook-mode", "enforce"])
        buffer.read.assert_called_once_with(dispatch.MAX_INPUT_BYTES + 1)
        self.assert_denied(result, "input_too_large")
        factory.assert_not_called()

    def image_post(self, size, *, fill="A", mime="application/octet-stream", **overrides):
        event = dict(self.event, hook_event_name="PostToolUse", tool_name="view_image",
                     tool_input={"path": "preview.png"}, tool_response=[{
                         "type": "input_image", "detail": "auto",
                         "image_url": f"data:{mime};base64," + fill * size,
                     }])
        event.update(overrides)
        return json.dumps(event).encode()

    def test_image_post_keeps_identity_and_digest_only_above_and_below_limit(self):
        def send(body):
            result, runtime, _, _ = self.invoke(body, arguments=["--event", "PostToolUse"])
            self.assertEqual(result, {})
            event = runtime.handle_hook.call_args.args[0]
            self.assertEqual(event["tool_use_id"], "call-a")
            self.assertEqual(event["tool_input"], {"path": "preview.png"})
            part, = event["tool_response"]
            self.assertEqual(part["type"], "input_image")
            self.assertEqual(part["detail"], "auto")
            url = json.loads(body)["tool_response"][0]["image_url"]
            self.assertEqual(part["image_url"], "sha256:" + hashlib.sha256(url.encode()).hexdigest())
            self.assertNotIn("success", event)
            self.assertLess(len(json.dumps(event)), 1024)
            self.assertNotIn("base64,", json.dumps(event))
            return event

        body = self.image_post(2_150_812)
        self.assertGreater(len(body), dispatch.MAX_INPUT_BYTES)
        self.assertEqual(send(body), send(body))
        self.assertNotEqual(send(body), send(self.image_post(2_150_812, fill="B")))
        send(self.image_post(4096, mime="image/png"))

    def test_small_mixed_image_result_preserves_text_and_error_without_binary_content(self):
        event = json.loads(self.image_post(2048))
        warning = {"type": "text", "text": "preview was incomplete"}
        event["tool_response"].extend([warning, dict(event["tool_response"][0])])
        event["error"] = "decode failed"
        result, runtime, _, _ = self.invoke(json.dumps(event).encode(), arguments=["--event", "PostToolUse"])
        self.assertEqual(result, {})
        recorded = runtime.handle_hook.call_args.args[0]
        self.assertEqual(recorded["error"], event["error"])
        self.assertEqual(recorded["tool_response"][1], warning)
        self.assertNotIn("base64,", json.dumps(recorded))

    def test_exact_image_wire_limit_and_header_order(self):
        body = self.image_post(dispatch.MAX_INPUT_BYTES, mime="image/webp")
        event = dict(reversed(list(json.loads(body).items())))
        body = b"\xef\xbb\xbf" + json.dumps(event).encode()
        with patch.object(dispatch, "MAX_IMAGE_INPUT_BYTES", len(body)):
            result, runtime, _, _ = self.invoke(body, arguments=["--event", "PostToolUse"])
            self.assertEqual(result, {})
            runtime.handle_hook.assert_called_once()
            output, _, factory, _ = self.invoke(body + b" ", arguments=["--event", "PostToolUse"])
            self.assertIn("input_too_large", output["systemMessage"])
            factory.assert_not_called()

    def test_oversize_exception_is_limited_to_one_well_formed_image_post(self):
        size = dispatch.MAX_INPUT_BYTES
        body = self.image_post(size)
        for invalid in (
            self.image_post(size, tool_name="Bash"),
            self.image_post(size, hook_event_name="Stop"),
            self.image_post(size, mime="text/plain"),
            self.image_post(size, fill="!"),
            self.image_post(size, extra="x" * size),
            self.image_post(size, tool_response=[], extra=json.loads(body)["tool_response"]),
            body.replace(b'"input_image"', b'"text"'),
            body.replace(b'"tool_name":', b'"tool_name":"Bash","tool_name":'),
            body[:-1],
        ):
            output, _, factory, _ = self.invoke(invalid, arguments=["--event", "PostToolUse"])
            self.assertIn("input_", output["systemMessage"])
            factory.assert_not_called()
        with patch.object(dispatch, "MAX_IMAGE_INPUT_BYTES", len(body) - 1):
            output, _, factory, _ = self.invoke(body, arguments=["--event", "PostToolUse"])
            self.assertIn("input_too_large", output["systemMessage"])
            factory.assert_not_called()

    def thread_post(self, text, *, error=False, **overrides):
        # Response before name, text before type: JSON object order is immaterial.
        event = {"tool_response": {"content": [{"text": text, "type": "text"}], "isError": error},
                 "session_id": self.event["session_id"], "cwd": str(self.workspace), "tool_use_id": "call-a",
                 "hook_event_name": "PostToolUse", "tool_name": "mcp__codex_app__read_thread",
                 "tool_input": {"threadId": "peer"}, **overrides}
        return json.dumps(event, ensure_ascii=False).encode("utf-8")

    def test_large_thread_receipt_keeps_status_and_identity_without_transcript(self):
        text = '对话\n"转义"\\' + "x" * dispatch.MAX_INPUT_BYTES
        for error in (False, True):
            body = self.thread_post(text, error=error)
            output, runtime, _, _ = self.invoke(body, arguments=["--event", "PostToolUse"])
            self.assertEqual(output, {})
            event = runtime.handle_hook.call_args.args[0]
            self.assertEqual(event["tool_input"], {"threadId": "peer"})
            self.assertEqual(event["tool_use_id"], "call-a")
            self.assertIs(event["truncated"], True)
            self.assertEqual(event["tool_response"], {
                "isError": error, "omitted_thread_text": {"sha256": hashlib.sha256(text.encode()).hexdigest(),
                                                          "bytes": len(text.encode())}})
            self.assertLess(len(json.dumps(event)), 1024)
        small = self.thread_post("small")
        _, runtime, _, _ = self.invoke(small, arguments=["--event", "PostToolUse"])
        self.assertEqual(runtime.handle_hook.call_args.args[0], json.loads(small))

    def test_thread_digest_reassembles_escapes_and_utf8_on_every_chunk_boundary(self):
        for ascii_only in (True, False):
            for offset in range(32):
                with self.subTest(ascii_only=ascii_only, offset=offset):
                    text = "x" * offset + ('\U0001f63a\u4e2d\n\\\t"\x00' * 65)
                    body = json.dumps(json.loads(self.thread_post(text)), ensure_ascii=ascii_only,
                                      sort_keys=ascii_only).encode("utf-8")
                    stream = io.BytesIO(body)
                    with patch.object(dispatch, "MAX_INPUT_BYTES", 512), patch.object(dispatch, "_THREAD_CHUNK", 32), \
                            patch.object(dispatch.sys, "stdin", types.SimpleNamespace(buffer=stream)):
                        result = dispatch._read_event("PostToolUse")
                    self.assertEqual(result["tool_response"]["omitted_thread_text"],
                                     {"bytes": len(text.encode()), "sha256": hashlib.sha256(text.encode()).hexdigest()})
                    self.assertEqual(stream.tell(), len(body))

    def test_thread_digest_never_drops_malformed_bytes_at_a_block_boundary(self):
        for malformed in (b'\\uD83D!', b'\\uDC03', b'\\uxyzz', b'\\?', b'\x00', b'\xe5\xae'):
            body = self.thread_post("x" * 1200).replace(b"x" * 1200, b"x" * 607 + malformed + b"x" * 600)
            with patch.object(dispatch, "MAX_INPUT_BYTES", 512), patch.object(dispatch, "_THREAD_CHUNK", 32), \
                    patch.object(dispatch.sys, "stdin", types.SimpleNamespace(buffer=io.BytesIO(body))):
                with self.assertRaises(ValueError):
                    dispatch._read_event("PostToolUse")

    def test_large_thread_exception_validates_exact_location_shape_and_budget(self):
        with patch.object(dispatch, "MAX_INPUT_BYTES", 1024):
            text = "x" * 1024
            body = self.thread_post(text)
            for invalid in (
                self.thread_post(text, tool_name="read_thread"),
                self.thread_post(text, hook_event_name="PreToolUse"),
                self.thread_post(text, error="false"),
                self.thread_post(text, extra=text),
                self.thread_post("", tool_input=json.loads(body)["tool_response"]),
                body.replace(b'"type": "text"', b'"type": "image"'),
                body.replace(b'"isError":', b'"isError":true,"isError":'),
                body.replace(b'"isError":', b'"success":true,"isError":'),
                body.replace(b'}]', b'},{"type":"text","text":"extra"}]'),
                body.replace(b"xxx", b"\\!x", 1), body[:-1],
            ):
                output, _, factory, _ = self.invoke(invalid, arguments=["--event", "PostToolUse"])
                self.assertIn("input_", output["systemMessage"])
                factory.assert_not_called()
            with patch.object(dispatch, "MAX_THREAD_INPUT_BYTES", len(body)):
                self.assertEqual(self.invoke(body, arguments=["--event", "PostToolUse"])[0], {})
                output, _, factory, _ = self.invoke(body + b" ", arguments=["--event", "PostToolUse"])
                self.assertIn("input_too_large", output["systemMessage"])
                factory.assert_not_called()

    def test_deeply_nested_json_is_a_safe_input_failure(self):
        result, _, factory, _ = self.invoke(
            b"[" * 2000 + b"0" + b"]" * 2000,
            arguments=["--event", "PreToolUse", "--hook-mode", "enforce"])
        self.assert_denied(result, "input_invalid")
        factory.assert_not_called()

    def test_event_mismatch_uses_fixed_event_for_fault_policy(self):
        body = json.dumps(dict(self.event, hook_event_name="Stop")).encode("utf-8")
        result, _, factory, _ = self.invoke(
            body, arguments=["--event", "PreToolUse", "--hook-mode", "enforce"])
        self.assert_denied(result, "event_mismatch")
        factory.assert_not_called()

    def test_missing_common_identity_is_rejected_before_runtime(self):
        result, _, factory, _ = self.invoke(
            json.dumps(dict(self.event, session_id=None)).encode("utf-8"),
            arguments=["--event", "PreToolUse", "--hook-mode", "enforce"])
        self.assert_denied(result, "input_invalid")
        factory.assert_not_called()

    def test_bad_config_without_confirmed_mode_reports_unknown_protection(self):
        (self.home / "config.json").write_text("{private-fault-detail", encoding="utf-8")
        result, _, _, _ = self.invoke(runtime_error=ValueError("private-fault-detail"))
        self.assertIn("runtime_unavailable", result["systemMessage"])
        self.assertIn("Protection mode is unknown", result["systemMessage"])
        self.assertNotIn("hookSpecificOutput", result)

    def test_valid_config_enforce_denies_database_failure(self):
        self.configure({"enforce_task_policy": True})
        result, _, _, _ = self.invoke(runtime_error=OSError("private-fault-detail"))
        self.assert_denied(result, "runtime_unavailable")

    def test_explicit_enforce_survives_bad_config(self):
        (self.home / "config.json").write_text("{", encoding="utf-8")
        result, _, _, _ = self.invoke(
            arguments=["--event", "PreToolUse", "--hook-mode", "enforce"],
            runtime_error=ValueError("private-fault-detail"))
        self.assert_denied(result, "runtime_unavailable")

    def test_observe_mode_warns_without_deny(self):
        result, _, _, _ = self.invoke(
            arguments=["--event", "PreToolUse", "--hook-mode", "observe"],
            runtime_error=OSError("private-fault-detail"))
        self.assertIn("runtime_unavailable", result["systemMessage"])
        self.assertNotIn("hookSpecificOutput", result)

    def test_session_start_diagnoses_contention_without_replaying_the_hook_or_exposing_details(self):
        raw = json.dumps(dict(self.event, hook_event_name="SessionStart", source="compact")).encode()
        for failure, reason in ((sqlite3.OperationalError("database is locked: private-fault-detail"), "database_busy"),
                                (sqlite3.OperationalError("private-fault-detail"), "storage_error"),
                                (ValueError("private-fault-detail"), "invalid_state")):
            with self.subTest(reason=reason):
                result, runtime, _, _ = self.invoke(raw, arguments=["--event", "SessionStart"], hook_error=failure)
                message = result["systemMessage"]
                for token in ("runtime_unavailable", "SessionStart", "handle_hook", reason):
                    self.assertIn(token, message)
                self.assertNotIn("private-fault-detail", message)
                self.assertNotIn("hookSpecificOutput", result)
                runtime.handle_hook.assert_called_once()
                runtime.close.assert_called_once()

    def test_release_guard_runs_before_runtime_and_fails_closed(self):
        result, _, factory, validator = self.invoke(
            arguments=["--event", "PreToolUse", "--hook-mode", "enforce"],
            validation_error=ValueError("private-fault-detail"))
        self.assert_denied(result, "release_unverified")
        factory.assert_not_called()
        validator.assert_called_once_with(dispatch.__file__)

    def test_posttool_failure_remains_informational_under_enforcement(self):
        body = json.dumps(dict(self.event, hook_event_name="PostToolUse")).encode("utf-8")
        result, _, _, _ = self.invoke(
            body, arguments=["--event", "PostToolUse", "--hook-mode", "enforce"],
            runtime_error=OSError("private-fault-detail"))
        self.assertIn("runtime_unavailable", result["systemMessage"])
        self.assertNotIn("hookSpecificOutput", result)

    def test_unconfirmed_busy_interrupt_keeps_error_and_gives_recovery_step(self):
        body = json.dumps(dict(self.event, hook_event_name="Interrupt")).encode("utf-8")
        result, runtime, _, _ = self.invoke(body, arguments=["--event", "Interrupt"],
                                           hook_error=sqlite3.OperationalError("database is locked"))
        message = result["systemMessage"]
        self.assertIn("Interrupt/handle_hook/database_busy", message)
        self.assertIn("session_context", message)
        self.assertNotIn("interrupt_staged", message)
        runtime.handle_hook.assert_called_once()

    def test_entry_mode_is_applied_to_runtime_and_takes_precedence(self):
        self.configure({"enforce_task_policy": False})
        result, runtime, _, _ = self.invoke(
            arguments=["--event", "PreToolUse", "--hook-mode", "enforce"],
            environment=dict(self.environment, ALP_HOOK_MODE="observe"))
        self.assertEqual(result, {})
        self.assertTrue(runtime.config["enforce_task_policy"])
        runtime.close.assert_called_once()

    def test_bad_response_fails_closed_and_closes_runtime(self):
        result, runtime, _, _ = self.invoke(
            arguments=["--event", "PreToolUse", "--hook-mode", "enforce"], response=[])
        self.assert_denied(result, "response_invalid")
        runtime.close.assert_called_once()

    def test_recorded_stop_diagnostic_is_preserved(self):
        body = json.dumps(dict(self.event, hook_event_name="Stop")).encode("utf-8")
        response = {"systemMessage": "Agent Learning [admin_schedule_failed]: event recorded."}
        result, runtime, _, _ = self.invoke(body, arguments=["--event", "Stop"], response=response)
        self.assertEqual(result, response)
        runtime.close.assert_called_once()

    def test_no_argument_source_entry_remains_compatible(self):
        result, runtime, _, _ = self.invoke(arguments=[])
        self.assertEqual(result, {})
        runtime.handle_hook.assert_called_once_with(self.event)

    def run_entry(self, arguments):
        from agent_learning.install import install
        destination = self.workspace / ".agents/plugins/agent-learning"
        if not destination.exists():
            install(destination, runtime_store=Path(self.temporary.name) / "releases",
                    panel_workspace=self.workspace)
        event = arguments[arguments.index("--event") + 1]
        manifest = json.loads((ROOT / "hooks/hooks.json").read_text(encoding="utf-8"))
        timeout = manifest["hooks"][event][0]["hooks"][0]["timeout"]
        result = subprocess.run(
            [sys.executable, "-B", str(ROOT / "hooks/dispatch.py"), *arguments],
            input=json.dumps(self.event, ensure_ascii=False).encode("utf-8"),
            cwd=self.workspace, env=self.environment, capture_output=True, timeout=timeout, check=False)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, b"")
        return json.loads(result.stdout.decode("utf-8"))

    def test_real_entry_enforce_overrides_observe_config(self):
        self.configure({"enforce_task_policy": False})
        result = self.run_entry(["--event", "PreToolUse", "--hook-mode", "enforce"])
        self.assertEqual(result["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertIn("当前任务状态", result["hookSpecificOutput"]["permissionDecisionReason"])
        self.assertTrue((self.home / "runtime.sqlite3").is_file())

    def test_real_image_post_closes_operation_without_storing_image_or_claiming_success(self):
        self.event.update(tool_name="view_image", tool_input={"path": "preview.png"})
        self.run_entry(["--event", "PreToolUse", "--hook-mode", "observe"])
        self.event = json.loads(self.image_post(2_150_812))
        for _ in range(2):
            result = self.run_entry(["--event", "PostToolUse", "--hook-mode", "observe"])
            self.assertNotIn("systemMessage", result)
        db = sqlite3.connect(self.home / "runtime.sqlite3")
        self.addCleanup(db.close)
        row, = db.execute("SELECT o.state,o.observation,o.conflict,e.type,e.payload FROM operations o "
                          "JOIN events e ON e.id=o.last_event WHERE o.tool_name='view_image'")
        state, observation, conflict, kind, payload = row
        self.assertNotIn(state, ("started", "running", "succeeded"))
        self.assertIn(observation, ("call_completed", "unknown"))
        self.assertEqual((kind, conflict), ("PostToolUse", 0))
        self.assertNotIn("base64,", payload)
        self.assertIn("sha256:", payload)
        self.assertEqual(db.execute("SELECT count(*) FROM events WHERE type='PostToolUse'").fetchone()[0], 1)

    def test_real_large_thread_post_closes_once_and_never_certifies_tool_success(self):
        for error in (False, True):
            ident = "thread-" + str(error)
            self.event = json.loads(self.thread_post("private-fixture" + "x" * dispatch.MAX_INPUT_BYTES,
                                                     error=error, tool_use_id=ident))
            post = self.event.pop("tool_response")
            self.event.update(hook_event_name="PreToolUse")
            self.run_entry(["--event", "PreToolUse", "--hook-mode", "observe"])
            self.event.update(hook_event_name="PostToolUse", tool_response=post)
            for _ in range(2):
                result = self.run_entry(["--event", "PostToolUse", "--hook-mode", "observe"])
                self.assertNotIn("systemMessage", result)
        db = sqlite3.connect(self.home / "runtime.sqlite3")
        self.addCleanup(db.close)
        rows = db.execute("SELECT o.observation,o.conflict,e.type,e.payload FROM operations o "
                          "JOIN events e ON e.id=o.last_event WHERE o.tool_name='mcp__codex_app__read_thread'").fetchall()
        self.assertCountEqual([row[0] for row in rows], ["call_completed", "failed"])
        for _, conflict, kind, payload in rows:
            self.assertEqual((kind, conflict), ("PostToolUse", 0))
            self.assertNotIn("private-fixture", payload)
            self.assertIn("omitted_thread_text", payload)
            self.assertIs(json.loads(payload)["truncated"], True)
        self.assertEqual(db.execute("SELECT count(*) FROM events WHERE type='PostToolUse'").fetchone()[0], 2)

    def test_real_entry_observe_overrides_enforce_config(self):
        self.configure({"enforce_task_policy": True})
        result = self.run_entry(["--event", "PreToolUse", "--hook-mode", "observe"])
        output = result["hookSpecificOutput"]
        self.assertEqual(output["hookEventName"], "PreToolUse")
        # Observe mode may advise task registration, but must never decide the
        # host's permission policy (including granting permission implicitly).
        self.assertNotIn("permissionDecision", output)
        self.assertNotIn("permissionDecisionReason", output)
        self.assertIn("session_context", output["additionalContext"])
        self.assertIn("task_update", output["additionalContext"])

        self.event["tool_use_id"] = "call-b"
        repeated = self.run_entry(["--event", "PreToolUse", "--hook-mode", "observe"])
        self.assertEqual(repeated, {}, "task advice must not repeat at an unchanged boundary")


if __name__ == "__main__":
    unittest.main()
