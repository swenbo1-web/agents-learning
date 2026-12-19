"""Offline checks through the installed entry, including two simultaneous release identities."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from agent_learning import install as installer
from agent_learning.codex_receipts import JOURNAL


class CodexReceiptEntryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.w = base / "sample"
        self.w.mkdir()
        self.home = base / "home"
        self.target = self.w / ".agents/plugins/agent-learning"
        self.store = base / "releases"
        self.old = installer.install(self.target, panel_workspace=self.w, runtime_store=self.store)
        self.db = self.home / "runtime.sqlite3"

    def fire(self, install, kind, mode="observe", **extra):
        event = dict(session_id="thread", cwd=str(self.w), hook_event_name=kind, **extra)
        path = Path(install["runtime_directory"])
        env = dict(os.environ, PYTHONPATH=str(path), ALP_HOME=str(self.home),
                   ALP_CONFIG=str(self.home / "config.json"), PYTHONDONTWRITEBYTECODE="1")
        for key in ("ALP_DISABLED", "ALP_HOOK_MODE", "ALP_CONTEXT_HANDLE"):
            env.pop(key, None)
        r = subprocess.run([sys.executable, "-B", str(path / "hooks/dispatch.py"), "--event", kind,
                            "--hook-mode", mode], input=json.dumps(event), env=env, cwd=self.w,
                           encoding="utf-8", capture_output=True, timeout=20, check=True)
        self.assertFalse(r.stderr)
        return json.loads(r.stdout)

    def test_old_hook_cannot_follow_changed_installation_or_bypass_enforcement(self):
        original = installer._copy_payload

        def build_variant(source, package, target):
            original(source, package, target)
            # Vary the export before its manifest is signed. Never edit a published runtime.
            if target.parent == self.store:
                (target / "variant.txt").write_text("variant", encoding="utf-8")

        with patch.object(installer, "_copy_payload", build_variant):
            new = installer.install(self.target, upgrade=True, expected_release_id=self.old["release_id"])
        self.assertNotEqual(new["release_id"], self.old["release_id"])
        for mode in ("observe", "enforce"):
            r = self.fire(self.old, "PreToolUse", mode, tool_name="Bash", tool_use_id="one")
            self.assertIn("[release_changed]", str(r))
            if mode == "enforce":
                self.assertEqual(r["hookSpecificOutput"]["permissionDecision"], "deny")
            self.assertFalse(self.db.exists())
        self.assertNotIn("release_", str(self.fire(new, "UserPromptSubmit", prompt="test")))
        receipt = self.target / "runtime-release.json"
        receipt.write_text("{}", encoding="utf-8")
        self.assertIn("[release_unverified]", str(self.fire(self.old, "PreToolUse")))

    def test_real_admission_timeout_then_live_post_on_separate_process(self):
        self.fire(self.old, "UserPromptSubmit", prompt="test")
        args = dict(tool_name="Bash", tool_use_id="one", tool_input={"command": "private command"})
        with closing(sqlite3.connect(self.db)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            result = self.fire(self.old, "PreToolUse", **args)
            self.assertIn("[receipt_staged]", result["systemMessage"])
            self.assertTrue((self.home / JOURNAL).is_file())
            writer.rollback()
            self.assertEqual(self.fire(self.old, "PostToolUse", tool_response={"exit_code": 0}, **args), {})
            self.assertEqual(writer.execute("SELECT decision,observation,conflict FROM operations").fetchall(),
                             [("observed", "succeeded", 0)])
            self.assertEqual(writer.execute("SELECT type,outcome FROM events WHERE operation IS NOT NULL "
                                            "ORDER BY rowid").fetchall(),
                             [("PreToolUse", "unknown"), ("PostToolUse", "succeeded")])

    def test_busy_interrupt_after_completed_tool_recovered_on_next_process_resume(self):
        from agent_learning.runtime import Runtime
        self.fire(self.old, "UserPromptSubmit", prompt="continue", turn_id="active-turn")
        with closing(Runtime(self.home, config={})) as runtime:
            task = runtime.task_update(runtime.project(self.w), "thread", "inspect the public result")
        args = dict(tool_name="Bash", tool_use_id="completed", turn_id="active-turn", tool_input={"command": "echo ok"})
        self.fire(self.old, "PreToolUse", **args)
        self.fire(self.old, "PostToolUse", tool_response={"exit_code": 0}, **args)
        with closing(sqlite3.connect(self.db)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            result = self.fire(self.old, "Interrupt", turn_id="active-turn")
            self.assertIn("[interrupt_staged]", result["systemMessage"])
            self.assertEqual(writer.execute("SELECT status FROM tasks").fetchone()[0], "active")
            writer.rollback()
            self.fire(self.old, "SessionStart", source="resume")
            self.assertEqual(writer.execute("SELECT id,status,write_version FROM tasks").fetchone(),
                             (task["id"], "paused", task["write_version"] + 1))
            self.assertEqual(writer.execute("SELECT state FROM operations").fetchone()[0], "succeeded")
            self.assertEqual(writer.execute("SELECT count(*) FROM events WHERE type='Interrupt'").fetchone()[0], 1)
            self.assertEqual(writer.execute("SELECT count(*) FROM admin_calls").fetchone()[0], 0)

    def test_busy_post_then_busy_interrupt_on_the_same_writer(self):
        from agent_learning.runtime import Runtime
        self.fire(self.old, "UserPromptSubmit", prompt="continue", turn_id="t")
        with closing(Runtime(self.home, config={})) as runtime:
            task = runtime.task_update(runtime.project(self.w), "thread", "inspect")
        args = dict(tool_name="Bash", tool_use_id="one", turn_id="t", tool_input={"command": "echo ok"})
        self.fire(self.old, "PreToolUse", **args)
        with closing(sqlite3.connect(self.db)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            post = self.fire(self.old, "PostToolUse", tool_response={"exit_code": 0}, **args)
            interrupt = self.fire(self.old, "Interrupt", turn_id="t")
            self.assertIn("[receipt_staged]", post["systemMessage"])
            self.assertIn("[interrupt_staged]", interrupt["systemMessage"])
            self.assertEqual(writer.execute("SELECT status FROM tasks").fetchone(), ("active",))
            writer.rollback()
            self.fire(self.old, "SessionStart", source="resume")
            self.fire(self.old, "Interrupt", turn_id="t")
            self.assertEqual(writer.execute("SELECT id,status,write_version FROM tasks").fetchone(),
                             (task["id"], "paused", task["write_version"] + 1))
            self.assertEqual(writer.execute("SELECT type,outcome FROM events WHERE operation IS NOT NULL "
                                            "ORDER BY rowid").fetchall(),
                             [("PreToolUse", "unknown"), ("PostToolUse", "unknown")])
            self.assertEqual(writer.execute("SELECT count(*) FROM admin_calls").fetchone()[0], 0)
            with closing(sqlite3.connect((self.home / JOURNAL).as_uri() + "?mode=ro", uri=True)) as journal:
                self.assertEqual(journal.execute("SELECT count(*) FROM pending").fetchone()[0], 0)
