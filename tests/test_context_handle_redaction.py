"""Capture credentials are projected away without replacing evidence identity."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from agent_learning.context_handle_redaction import (
    context_handle_value_spans, has_context_handle_text, redact_context_handle_text, redact_context_handles,
)
from agent_learning.event_capture import business_evidence_digest, prepare_event
from agent_learning.runtime import ContractError, Runtime, clean, digest, encode


class ContextHandleMaskingTests(unittest.TestCase):
    HANDLE = "af" * 16

    def test_labelled_shell_json_unicode_quotes_and_deep_escape_runs(self):
        quoted = encode({"parent_context_handle": self.HANDLE, "summary": "keep public evidence"})
        deep = quoted
        for _ in range(9):
            deep = encode(deep)
        html_json = encode({"stdout": quoted}).replace('\\"', r'\u0022')
        html_assignment = r'{\u0022ALP_CONTEXT_HANDLE\u0022: \u0022' + self.HANDLE + r'\u0022}'
        cases = (
            f"[Agent Learning] context_handle={self.HANDLE}; host_epoch=5",
            f"$env:ALP_CONTEXT_HANDLE = '{self.HANDLE}'",
            quoted,
            html_json,
            deep,
            "prefix includes a NUL\0" + html_json,
            html_assignment,
            encode(encode(html_assignment)),
        )
        for index, text in enumerate(cases):
            with self.subTest(encoding=index):
                self.assertTrue(has_context_handle_text(text))
                self.assertEqual([self.HANDLE], [text[start:end] for start, end in context_handle_value_spans(text)])
                masked = redact_context_handle_text(text)
                self.assertEqual(text.replace(self.HANDLE, "[REDACTED]"), masked)
                self.assertFalse(has_context_handle_text(masked))
                self.assertEqual(masked, redact_context_handle_text(masked))

    def test_exact_issued_handle_masks_only_standalone_known_values(self):
        text = "; ".join((self.HANDLE.upper(), "0" * 32, "0" + self.HANDLE, "context_handle_label: " + "0" * 32))
        self.assertFalse(has_context_handle_text(text))
        active = {self.HANDLE}
        self.assertTrue(has_context_handle_text(text, known_handles=active))
        self.assertEqual(text.replace(self.HANDLE.upper(), "[REDACTED]", 1),
                         redact_context_handle_text(text, known_handles=active))
        self.assertEqual(text, redact_context_handle_text(text))

    def test_structured_fields_preserve_unrelated_branches(self):
        public = {"label": "case", "checksum": "c" * 32}
        value = {"scope": [public, {"contextHandle": self.HANDLE, "value": {"ALP_CONTEXT_HANDLE": self.HANDLE}}]}
        masked = redact_context_handles(value)
        self.assertEqual({"scope": [public, {"contextHandle": "[REDACTED]", "value": {"ALP_CONTEXT_HANDLE": "[REDACTED]"}}]}, masked)
        self.assertIs(public, masked["scope"][0])
        self.assertIs(masked, redact_context_handles(masked))
        self.assertEqual(self.HANDLE, value["scope"][1]["contextHandle"])


class ContextHandleCaptureTests(unittest.TestCase):
    def setUp(self):
        isolated = tempfile.TemporaryDirectory(prefix="context-handle-capture-")
        self.addCleanup(isolated.cleanup)
        root = Path(isolated.name)
        self.workspace = root / "project"
        self.workspace.mkdir()
        self.home = root / "home"
        environment = patch.dict(os.environ, {
            "ALP_HOME": str(self.home), "ALP_CONFIG": str(root / "config.json"),
            "ALP_RUNTIME_STORE": str(root / "runtime-releases"), "CODEX_HOME": str(root / "codex-home"),
            "TMP": str(root), "TEMP": str(root), "TMPDIR": str(root),
        })
        environment.start()
        self.addCleanup(environment.stop)
        self.runtime = Runtime(self.home, config={"event_max_chars": 512})
        self.addCleanup(self.runtime.close)
        self.project = self.runtime.project(self.workspace)
        self.handle = self.runtime.register_context(self.project, "privacy-chat")["context_handle"]

    def long_stdout(self):
        return "a" * 2400 + encode({"context_handle": self.handle}) + "b" * 15

    def test_real_hook_masks_before_capture_clip_and_keeps_business_evidence(self):
        visible = {"tool_name": "exec_command", "tool_response": {"stdout": self.long_stdout(), "exit_code": 0}}
        old_text, old_digest = prepare_event(visible, 512, _clean=clean)
        current_text, current_digest = prepare_event(visible, 512)
        self.assertTrue(json.loads(old_text)["truncated"])
        self.assertIn(self.handle, old_text)
        self.assertNotIn("context_handle", old_text)
        self.assertNotIn(self.handle, current_text)
        self.assertEqual(old_digest, current_digest)

        public_hook = {"hook_event_name": "PostToolUse", "session_id": "privacy-chat", "tool_use_id": "run",
                       "cwd": str(self.workspace), **visible}
        self.runtime.handle_hook(public_hook)
        event = self.runtime.db.execute("SELECT payload,capture_digest,business_digest,outcome FROM events "
                                        "WHERE type='PostToolUse'").fetchone()
        captured = {**visible, "agent_identity_known": False}
        self.assertEqual(digest(clean(captured)), event["capture_digest"])
        self.assertEqual(business_evidence_digest({**captured, "host_epoch": self.runtime.session_epoch()}), event["business_digest"])
        self.assertEqual("succeeded", event["outcome"])
        self.assertTrue(json.loads(event["payload"])["truncated"])
        self.assertNotIn(self.handle, event["payload"])

    def test_replay_of_previous_clipped_payload_requires_unchanged_authority(self):
        visible = {"tool_name": "exec_command", "tool_response": {"stdout": self.long_stdout()},
                   "details": '{"api_key":"synthetic key"}'}
        with self.runtime.transaction():
            original, _ = self.runtime._event(self.project, "privacy-chat", "PostToolUse", visible, event_id="stable")
            previous, previous_digest = prepare_event(visible, 512, _clean=clean)
            self.assertIn(self.handle, previous)
            self.assertEqual(original["capture_digest"], previous_digest)
            self.runtime.db.execute("UPDATE events SET payload=? WHERE id=?", (previous, original["id"]))

        with self.runtime.transaction():
            replay, fresh = self.runtime._event(self.project, "privacy-chat", "PostToolUse", visible, event_id="stable")
        self.assertFalse(fresh)
        self.assertEqual(previous, replay["payload"])
        self.assertEqual(original["id"], replay["id"])
        self.assertEqual(original["business_digest"], replay["business_digest"])
        changed = {**visible, "tool_response": {"stdout": self.long_stdout().replace(self.handle, "a1" * 16)}}
        with self.assertRaisesRegex(ContractError, "reused with different content"):
            self.runtime.record_event(self.project, "privacy-chat", "PostToolUse", changed, event_id="stable")
        self.assertEqual(1, self.runtime.db.execute("SELECT COUNT(*) FROM events WHERE type='PostToolUse'").fetchone()[0])

    def test_older_unsigned_placeholder_cannot_verify_a_new_private_value(self):
        previous = {"text": "context_handle=[REDACTED]"}
        first = self.runtime.record_event(self.project, "privacy-chat", "Stop", previous, event_id="unsigned")
        self.runtime.db.execute("UPDATE events SET capture_digest=NULL WHERE id=?", (first["id"],))
        unchanged = self.runtime.record_event(self.project, "privacy-chat", "Stop", previous, event_id="unsigned")
        self.assertEqual(first["id"], unchanged["id"])
        with self.assertRaisesRegex(ContractError, "reused with different content"):
            self.runtime.record_event(self.project, "privacy-chat", "Stop", {"text": "context_handle=" + self.handle},
                                      event_id="unsigned")


if __name__ == "__main__":
    unittest.main()
