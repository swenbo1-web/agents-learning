"""Run both fixed releases against one isolated project during a Codex rollout."""
from contextlib import closing, redirect_stdout
import io
import json
import os
from pathlib import Path
import queue
import re
import sqlite3
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from agent_learning import cli, install as installer
from agent_learning.codex_actions import _write_atomic
from agent_learning.codex_connect import ENV, SERVER, _document, _string, _strings, connect
from agent_learning.codex_rollout import marker
from agent_learning.panel_ui import MIME_TYPE, UI_EXTENSION
from agent_learning.runtime import ContractError, Runtime


class CodexRolloutEntryTests(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory(prefix="roll-")
        self.addCleanup(area.cleanup)
        root = Path(area.name).resolve()
        self.workspace, self.other = root / "project", root / "unrelated"
        self.old, self.new = root / "exports/old", root / "exports/new"
        self.store, self.home = root / "releases", root / "home"
        self.config, self.codex_home = self.home / "config.json", root / "codex"
        tmp = root / "tmp"
        for directory in (self.workspace, self.other, self.home, tmp):
            directory.mkdir()
        (self.other / ".git").mkdir()
        self.config.write_text(json.dumps({name: {"enabled": False} for name in
                                         ("admin", "scheduler", "software_updates", "hindsight")}), encoding="utf-8")
        self.env = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "WINDIR", "LANG") if key in os.environ}
        self.env.update(ALP_HOME=str(self.home), ALP_CONFIG=str(self.config), ALP_RUNTIME_STORE=str(self.store),
                        CODEX_HOME=str(self.codex_home), HOME=str(root), USERPROFILE=str(root), LOCALAPPDATA=str(root),
                        TMP=str(tmp), TEMP=str(tmp), TMPDIR=str(tmp), PYTHONDONTWRITEBYTECODE="1",
                        PYTHONNOUSERSITE="1", PYTHONIOENCODING="utf-8")

    def client(self, release):
        # Launch exactly the executable and arguments published to the project.
        fields = _document((self.workspace / ".codex/config.toml").read_text(encoding="utf-8"))[1]
        command = _string(fields[(*SERVER, "command")][2])
        args = _strings(fields[(*SERVER, "args")][2])
        self.assertEqual(command, release["python"])
        self.assertEqual(args[:2], ["-B", str(Path(release["runtime_directory"]) / "scripts/learning.py")])
        self.assertEqual(args.count("--panel-installation"), 1)
        self.assertEqual(args[args.index("--panel-installation") + 1], str(self.old))
        self.assertEqual(_string(fields[(*SERVER, "cwd")][2]), str(self.workspace))
        for key in ("ALP_HOME", "ALP_CONFIG"):
            self.assertEqual(_string(fields[(*ENV, key)][2]), self.env[key])
        process = subprocess.Popen([command, *args], cwd=self.workspace, env=self.env, encoding="utf-8",
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        replies = queue.Queue()

        def read():
            for line in process.stdout:
                replies.put(line)
            replies.put(None)

        reader = threading.Thread(target=read, daemon=True)
        reader.start()

        def close():
            process.stdin.close()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
            reader.join(timeout=2)
            process.stdout.close()
            process.stderr.close()

        self.addCleanup(close)
        serial = 0

        def request(method, params=None):
            nonlocal serial
            serial += 1
            message = {"jsonrpc": "2.0", "method": method, "params": params or {}}
            if method != "notifications/initialized":
                message["id"] = serial
            process.stdin.write(json.dumps(message) + "\n")
            process.stdin.flush()
            if "id" in message:
                line = replies.get(timeout=30)
                if line is None:
                    self.fail("MCP exited before replying: " + process.stderr.read())
                reply = json.loads(line)
                self.assertEqual(reply["id"], serial, reply)
                self.assertNotIn("error", reply, reply)
                return reply["result"]

        request("initialize", {"protocolVersion": "2025-11-25",
                               "capabilities": {"extensions": {UI_EXTENSION: {"mimeTypes": [MIME_TYPE]}}},
                               "clientInfo": {"name": "offline-rollout", "version": "1"}})
        request("notifications/initialized")
        self.assertIn("learning_status", {tool["name"] for tool in request("tools/list")["tools"]})
        return request

    def prompt(self, release, cwd, session):
        event = {"hook_event_name": "UserPromptSubmit", "session_id": session, "cwd": str(cwd),
                 "turn_id": session + "-turn", "prompt": "Inspect the rollout."}
        script = Path(release["runtime_directory"]) / "hooks/dispatch.py"
        result = subprocess.run([release["python"], "-B", str(script), "--event", "UserPromptSubmit",
                                 "--hook-mode", "observe"], cwd=cwd, env=self.env, input=json.dumps(event),
                                encoding="utf-8", capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(result.stderr)
        return json.loads(result.stdout)

    def prepare(self, mode="observe"):
        options = dict(panel_workspace=self.workspace, runtime_store=self.store, hook_mode=mode)
        old = installer.install(self.old, **options)
        copy_payload = installer._copy_payload

        def variant(source, package, target):
            copy_payload(source, package, target)
            if target.parent == self.store:
                # Alter a managed resource before hashing so both exports pass full inspection.
                with (target / "README.md").open("a", encoding="utf-8") as stream:
                    stream.write("\nOffline rollout fixture.\n")

        with patch.object(installer, "_copy_payload", variant):
            new = installer.install(self.new, **options)
        self.assertNotEqual(old["release_id"], new["release_id"])
        wiring = dict(home=self.home, config=self.config, codex_home=self.codex_home)
        connect(self.old, self.workspace, **wiring)
        return old, new, wiring

    def test_rollout_rechecks_all_projects_before_changing_any_files(self):
        _, _, wiring = self.prepare()
        host = self.codex_home / "config.toml"
        project = self.workspace / ".codex/config.toml"
        backups = self.codex_home / "agent-learning-backups"
        route = marker(self.old)

        def snapshot():
            return (host.read_bytes(), project.read_bytes(), route.read_bytes() if route.exists() else None,
                    set(backups.iterdir()))

        def run(*args):
            out = io.StringIO()
            with redirect_stdout(out):
                code = cli.main(["--home", str(self.home), "--workspace", str(self.workspace), *args])
            return code, json.loads(out.getvalue())

        args = ["codex-connect", "--installation", str(self.new), "--rolling-from", str(self.old),
                "--config", str(self.config), "--codex-home", str(self.codex_home)]
        before = snapshot()
        code, result = run(*args)
        self.assertEqual((code, result["status"]), (3, "deferred"))
        self.assertEqual(result["pending_installation"], str(self.new))
        self.assertEqual(result["planned_project_launcher"], "current")
        self.assertNotIn("project_launcher", result)
        self.assertNotIn("installation", result)
        self.assertFalse((self.home / "runtime.sqlite3").exists())
        self.assertEqual(snapshot(), before)
        r = Runtime(self.home, config={"admin": {"enabled": False}, "scheduler": {"enabled": False}})
        self.addCleanup(r.close)

        def event(path, name, kind, agent=None):
            pid = r.project(path)
            with r.transaction():
                r.bind_session(pid, name)
                r._event(pid, name, kind, {"prompt": "private-test-marker"}, agent_id=agent)

        event(self.workspace, "one", "Stop")
        code, preview = run(*args, "--check")
        self.assertEqual((code, preview["status"]), (0, "needs_connection"))
        self.assertEqual(preview["activity_check"]["state"], "quiet")
        self.assertEqual(snapshot(), before)
        # A different project starts between a clean preview and the actual switch.
        event(self.other, "other", "UserPromptSubmit")
        event(self.other, "other", "Stop", "child")
        version = r.db.execute("PRAGMA data_version").fetchone()
        for extra in ([], ["--keep-project-launcher"], ["--check"], ["--offline-rollout"]):
            code, blocked = run(*args, *extra)
            self.assertEqual((code, blocked["status"], blocked["reason"]), (3, "deferred", "recent_host_activity"))
            self.assertEqual(blocked["changed_configs"], [])
            self.assertFalse(blocked["restart_required"])
            self.assertNotIn("private-test-marker", json.dumps(blocked))
            self.assertEqual(snapshot(), before)
        self.assertEqual(r.db.execute("PRAGMA data_version").fetchone(), version)
        event(self.other, "other", "Stop")
        code, switched = run(*args)
        self.assertEqual((code, switched["status"]), (0, "connected"))
        self.assertTrue(route.is_file())
        before = snapshot()
        event(self.workspace, "one", "UserPromptSubmit")
        self.assertEqual(run(*args)[1]["changed_configs"], [])
        self.assertEqual(run("codex-upgrade-check")[0], 3)
        code, pending = run(*args, "--finish-rollout")
        self.assertEqual((code, pending["pending_rollout"]), (3, "finish"))
        self.assertNotIn("rollout", pending)
        self.assertEqual(snapshot(), before)
        event(self.workspace, "one", "Stop")
        self.assertEqual(run("codex-upgrade-check")[0], 0)
        self.assertEqual(run(*args, "--finish-rollout")[0], 0)
        self.assertFalse(route.exists())

    def test_existing_and_fresh_workers_and_hooks_share_only_the_wired_project(self):
        old, new, wiring = self.prepare()
        existing = self.client(old)
        connect(self.new, self.workspace, rolling_from=self.old, offline_rollout=True, **wiring)
        self.assertIn("learning_status", {tool["name"] for tool in existing("tools/list")["tools"]})
        status = existing("tools/call", {"name": "learning_status", "arguments": {"view": "summary"}})
        self.assertFalse(status["isError"], status)
        fresh = self.client(new)
        self.assertTrue(fresh("resources/list")["resources"])
        for release, client, session in ((old, existing, "old-chat"), (new, fresh, "new-chat")):
            hook = self.prompt(release, self.workspace, session)
            context = hook["hookSpecificOutput"]["additionalContext"]
            match = re.search(r"context_handle=([a-f0-9]{32})", context)
            self.assertIsNotNone(match, hook)
            result = client("tools/call", {"name": "session_context", "arguments": {"context_handle": match[1]}})
            self.assertFalse(result["isError"], result)
            self.assertEqual(result["structuredContent"]["conversation_id"], session)
            self.assertEqual(self.prompt(release, self.other, session + "-outside"), {})

        uri = (self.home / "runtime.sqlite3").as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as database:
            events = database.execute("SELECT conversation, project FROM events "
                                      "WHERE type='UserPromptSubmit' ORDER BY conversation").fetchall()
            self.assertEqual([session for session, _ in events], ["new-chat", "old-chat"])
            self.assertEqual(len({project for _, project in events}), 1)
            self.assertEqual(database.execute("SELECT count(*) FROM projects").fetchone()[0], 1)
            self.assertEqual(database.execute("SELECT count(*) FROM admin_calls").fetchone()[0], 0)
        # Revoking the explicit pair also closes the visual interface on the new connection.
        marker(self.old).unlink()
        self.assertEqual(fresh("tools/list")["tools"], [])
        self.assertEqual(fresh("resources/list").get("resources"), [])
        self.assertIn("learning_status", {tool["name"] for tool in existing("tools/list")["tools"]})
        self.assertIn("[release_changed]", str(self.prompt(new, self.workspace, "revoked")))

    def test_wiring_is_guarded_reversible_and_idempotent(self):
        old, new, wiring = self.prepare()
        project = self.workspace / ".codex/config.toml"
        host = self.codex_home / "config.toml"
        route = marker(self.old)
        before = project.read_bytes(), host.read_bytes()
        options = dict(wiring, rolling_from=self.old, offline_rollout=True)
        plan = connect(self.new, self.workspace, check=True, **options)
        self.assertEqual(plan["status"], "needs_connection")
        self.assertIn("--offline-rollout", plan["connect_argv"])
        self.assertTrue(plan["offline_rollout"])
        self.assertFalse(route.exists())
        self.assertEqual((project.read_bytes(), host.read_bytes()), before)

        def fail_last(path, raw):
            if path == project:
                raise OSError("simulated project config conflict")
            _write_atomic(path, raw)

        with patch("agent_learning.codex_connect._write_atomic", side_effect=fail_last):
            with self.assertRaisesRegex(OSError, "simulated"):
                connect(self.new, self.workspace, **options)
        self.assertFalse(route.exists())
        self.assertEqual((project.read_bytes(), host.read_bytes()), before)
        connect(self.new, self.workspace, **options)
        self.assertEqual(connect(self.new, self.workspace, **options)["changed_configs"], [])
        third = self.old.with_name("another")
        installer.install(third, runtime_store=self.store, panel_workspace=self.workspace, hook_mode="observe")
        with self.assertRaisesRegex(ContractError, "finish the Codex rollout"):
            connect(third, self.workspace, **wiring)
        for endpoint in (self.old, self.new):
            with self.assertRaisesRegex(ContractError, "finish the Codex rollout"):
                installer.install(endpoint, upgrade=True)
            with self.assertRaisesRegex(ContractError, "finish the Codex rollout"):
                connect(endpoint, self.workspace, **wiring)
        raw = route.read_bytes()
        route.write_bytes(b"{}")
        with self.assertRaises(ContractError):
            connect(self.new, self.workspace, finish_rollout=True, **options)
        self.assertEqual(route.read_bytes(), b"{}")
        route.write_bytes(raw)
        connect(self.new, self.workspace, finish_rollout=True, **options)
        self.assertFalse(route.exists())
        self.assertTrue(self.old.is_dir())
        self.assertEqual(connect(self.new, self.workspace, check=True, **wiring)["changes_needed"], [])
        self.assertIn("[release_changed]", str(self.prompt(old, self.workspace, "retired")))
        self.assertIn("hookSpecificOutput", self.prompt(new, self.workspace, "current"))

    def test_preserve_disabled_custom_and_unrelated_connections(self):
        old, new, wiring = self.prepare()
        project = self.workspace / ".codex/config.toml"
        original = project.read_bytes()
        for substitute in (b"enabled = false", b'enabled = true\ndisabled_tools = ["task_update"]'):
            changed = original.replace(b"enabled = true", substitute, 1)
            project.write_bytes(changed)
            with self.assertRaises(ContractError):
                connect(self.new, self.workspace, rolling_from=self.old, **wiring)
            self.assertEqual(project.read_bytes(), changed)
        project.write_bytes(original)
        with self.assertRaises(ContractError):
            connect(self.new, self.workspace, rolling_from=self.old, **dict(wiring, home=self.other))
        foreign = self.new.with_name("foreign")
        installer.install(foreign, runtime_store=self.store, panel_workspace=self.other, hook_mode="observe")
        with self.assertRaises(ContractError):
            connect(self.new, self.workspace, rolling_from=foreign, **wiring)
        self.assertFalse(marker(self.old).exists())
        self.assertFalse((self.home / "runtime.sqlite3").exists())

    def test_shared_entry_cannot_relax_a_pinned_enforcement_mode(self):
        _, new, wiring = self.prepare("enforce")
        connect(self.new, self.workspace, rolling_from=self.old, offline_rollout=True, **wiring)
        event = {"hook_event_name": "PreToolUse", "session_id": "a", "cwd": str(self.workspace),
                 "tool_name": "Bash", "tool_use_id": "one", "tool_input": {"command": "example"}}
        script = Path(new["runtime_directory"]) / "hooks/dispatch.py"
        for args in ([], ["--hook-mode", "observe"]):
            result = subprocess.run([new["python"], "-B", str(script), "--event", "PreToolUse", *args],
                                    cwd=self.workspace, env=self.env, input=json.dumps(event),
                                    encoding="utf-8", capture_output=True, timeout=30, check=True)
            self.assertEqual(json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertFalse((self.home / "runtime.sqlite3").exists())
