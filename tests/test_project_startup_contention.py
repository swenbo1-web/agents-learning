"""A warm project connection must remain readable during another host's write."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from agent_learning.runtime import Runtime


SOURCE = Path(__file__).resolve().parents[1]


class ProjectStartupContentionTests(unittest.TestCase):
    def setUp(self):
        area = SOURCE / "build" / "local"
        area.mkdir(parents=True, exist_ok=True)
        temp = TemporaryDirectory(prefix="project-startup-", dir=area)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.home = self.root / "home"
        self.project = self.root / "project"
        self.other = self.root / "other"
        tmp = self.root / "tmp"
        for workspace in (self.project, self.other):
            (workspace / ".git").mkdir(parents=True)
        tmp.mkdir()
        self.env = {**os.environ, "PYTHONPATH": str(SOURCE), "ALP_HOME": str(self.home),
                    "ALP_CONFIG": str(self.root / "empty-config.json"),
                    "ALP_RUNTIME_STORE": str(self.root / "runtime-releases"),
                    "CODEX_HOME": str(self.root / "codex-home"), "TMP": str(tmp), "TEMP": str(tmp),
                    "TMPDIR": str(tmp)}
        self.env.pop("ALP_CONTEXT_HANDLE", None)
        self.env.pop("ALP_DISABLED", None)

    def _run(self, args, data):
        executed = subprocess.run([sys.executable, "-B", *args], input=data, capture_output=True,
                                  cwd=SOURCE, env=self.env, text=True, encoding="utf-8", timeout=10)
        self.assertEqual(executed.returncode, 0, executed.stderr or executed.stdout)
        return [json.loads(line) for line in executed.stdout.splitlines() if line.strip()]

    def _serve(self, host, handle):
        requests = [
            {"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                                                          "clientInfo": {"name": "fixture", "version": "1"}}},
            {"method": "notifications/initialized"},
            {"id": 2, "method": "tools/call", "params": {"name": "session_context",
                                                          "arguments": {"context_handle": handle}}},
        ]
        replies = self._run(["-m", "agent_learning.cli", "--workspace", str(self.project), "serve", "--host", host],
                            "\n".join(json.dumps({"jsonrpc": "2.0", **request}) for request in requests) + "\n")
        self.assertEqual([reply["id"] for reply in replies], [1, 2], replies)
        result = replies[-1]["result"]
        self.assertFalse(result.get("isError"), result)
        return json.loads(result["content"][0]["text"])

    def _native(self, workspace, session_id, **request):
        payload = {"workspace": str(workspace), "session_id": session_id, "tool": "session_context", "args": {},
                   **request}
        return self._run([str(SOURCE / "hooks" / "dsh_tool.py")], json.dumps(payload))[0]

    def test_registered_sessions_survive_a_concurrent_sqlite_writer(self):
        bindings = {}
        for host in ("codex", "antigravity", "dsh"):
            with closing(Runtime(self.home, config={}, host=host)) as runtime:
                project = runtime.project(self.project)
                bindings[host] = runtime.register_context(project, runtime.host_conversation("same-native-id"))
                if host == "dsh":
                    child = runtime.register_context(project, runtime.host_conversation("same-native-id"), "child-1")
                    runtime.project(self.other)
                    # Exercise even a stale health checkpoint that would
                    # advance opportunistically when the writer is available.
                    runtime.db.execute("UPDATE projects SET generation=generation+1 WHERE id=?", (project,))

        with closing(sqlite3.connect(self.home / "runtime.sqlite3")) as writer:
            writer.execute("BEGIN IMMEDIATE")
            for host in ("codex", "antigravity"):
                with self.subTest(host=host):
                    expected = bindings[host]
                    result = self._serve(host, expected["context_handle"])
                    self.assertTrue(result["context_bound"])
                    self.assertEqual((result["project_id"], result["conversation_id"]),
                                     (expected["project_id"], expected["conversation_id"]))
            observed = self._native(self.project, "same-native-id")
            self.assertTrue(observed["ok"], observed)
            self.assertEqual(observed["result"]["context_handle"], bindings["dsh"]["context_handle"])
            observed_child = self._native(self.project, "same-native-id", agent_id="child-1")
            self.assertTrue(observed_child["ok"], observed_child)
            self.assertEqual(observed_child["result"]["context_handle"], child["context_handle"])
            self.assertEqual(observed_child["result"]["task_access"], "parent_read_only")
            wrong_project = self._native(self.other, "same-native-id")
            self.assertFalse(wrong_project["ok"], wrong_project)
            self.assertIn("bound to a different workspace", wrong_project["error"])
            wrong_host = self._native(self.project, "antigravity:default:same-native-id")
            self.assertFalse(wrong_host["ok"], wrong_host)
            self.assertIn("reserved host namespace", wrong_host["error"])
            self.assertTrue(writer.in_transaction)

        with closing(Runtime(self.home, config={}, host="dsh")) as runtime:
            self.assertEqual(runtime.project(self.project), project)
            self.assertEqual(runtime._knowledge_health_observation["state"], "completed")
            runtime.scope_account_changed()
        fresh_epoch = self._native(self.project, "same-native-id")
        self.assertTrue(fresh_epoch["ok"], fresh_epoch)
        self.assertGreater(fresh_epoch["result"]["host_epoch"], bindings["dsh"]["host_epoch"])
        self.assertNotEqual(fresh_epoch["result"]["context_handle"], bindings["dsh"]["context_handle"])
        first_read = self._native(self.project, "new-native-id")
        self.assertTrue(first_read["ok"], first_read)
        self.assertTrue(first_read["result"]["context_bound"])
        self.assertNotEqual(first_read["result"]["context_handle"], bindings["dsh"]["context_handle"])

    def test_new_path_and_missing_project_still_require_registration(self):
        nested = self.project / "nested"
        nested.mkdir()
        alias = "fixture-project-alias"
        config = {"project_aliases": {str(self.project): alias}}
        with closing(Runtime(self.home, config=config)) as runtime:
            self.assertEqual(runtime.project(self.project), alias)
            with closing(sqlite3.connect(self.home / "runtime.sqlite3")) as writer:
                writer.execute("BEGIN IMMEDIATE")
                runtime.db.execute("PRAGMA busy_timeout=0")
                self.assertEqual(runtime.project(self.project), alias)
                with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                    runtime.project(nested)
                with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                    runtime.project(self.other)
                self.assertEqual(runtime.db.execute("SELECT COUNT(*) FROM project_paths").fetchone()[0], 1)
            self.assertEqual(runtime.project(nested), alias)
            self.assertNotEqual(runtime.project(self.other), alias)
            self.assertEqual(runtime.db.execute("SELECT COUNT(*) FROM project_paths").fetchone()[0], 3)
            orphan = self.root / "orphan"
            (orphan / ".git").mkdir(parents=True)
            orphan_id = "fixture-orphan-project"
            runtime.db.execute("INSERT INTO project_paths VALUES(?,?)", (os.path.normcase(str(orphan)), orphan_id))
            self.assertEqual(runtime.project(orphan), orphan_id)
            self.assertIsNotNone(runtime.db.execute("SELECT 1 FROM projects WHERE id=?", (orphan_id,)).fetchone())


if __name__ == "__main__":
    unittest.main()
