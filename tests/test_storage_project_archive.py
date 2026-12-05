"""Portable archives retain selected project evidence without runtime authority."""
import gzip
import hashlib
import json
import os
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from agent_learning.antigravity import AntigravityAdapter
from agent_learning.runtime import ContractError, Runtime, encode
from agent_learning.storage_project_archive import FORMAT, export_project_archive, restore_project_archive, verify_project_archive


class ProjectArchiveTests(unittest.TestCase):
    def setUp(self):
        base = Path(__file__).resolve().parents[1] / "build/local/storage-project-archive"
        base.mkdir(parents=True, exist_ok=True)
        sandbox = tempfile.TemporaryDirectory(dir=base)
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name)
        self.home = self.root / "home"
        self.workspace = self.root / "workspace"
        self.other = self.root / "other"
        for root in (self.workspace, self.other):
            root.mkdir()
            (root / ".git").mkdir()
        environment = patch.dict(os.environ, {
            "ALP_HOME": str(self.home), "ALP_CONFIG": str(self.root / "config.json"),
            "ALP_RUNTIME_STORE": str(self.root / "runtime-releases"), "CODEX_HOME": str(self.root / "codex-home"),
            "TMP": str(self.root), "TEMP": str(self.root), "TMPDIR": str(self.root),
        })
        environment.start()
        self.addCleanup(environment.stop)
        temporary_root = patch.object(tempfile, "tempdir", str(self.root))
        temporary_root.start()
        self.addCleanup(temporary_root.stop)
        self.runtime = Runtime(self.home)
        self.addCleanup(self.runtime.close)
        self.project = self.runtime.project(self.workspace)
        self.other_project = self.runtime.project(self.other)
        self.archive = self.root / "archive.gz"

    def export(self):
        return export_project_archive(self.home, self.workspace, self.archive)

    def event(self, project, kind, payload):
        event, _ = self.runtime._event(project, "sample", kind, payload)
        return event

    def test_round_trip_preserves_provenance_and_excludes_other_projects_and_authority(self):
        runtime_db = self.runtime.db
        handle = self.runtime.register_context(self.project, "sample")["context_handle"]
        with self.runtime.transaction():
            initial = self.event(self.project, "PreToolUse", {
                "tool_input": {"context_handle": handle, "modelSettings": {"base_url": "private-model-endpoint"}},
                "comment": f"binding context_handle={handle}",
            })
            foreign = self.event(self.other_project, "PostToolUse", {"foreign": "unrelated evidence"})
            task = self.event(self.project, "TaskUpdate", {
                "goal": "Public goal", "status": "active", "write_version": 1, "scope": {"opaque": "private-task"},
            })
            approval = self.event(self.project, "ExecutionApproval", {
                "rules": {"allowed_paths": ["private-policy"]}, "write_version": 2, "execution_epoch": 9,
            })
            tool = self.event(self.project, "PostToolUse", {
                "tool_name": "mcp__agent_learning__task_update",
                "tool_input": {"scope": {"opaque": "private-tool-scope"}},
                "tool_response": {"isError": False, "content": ['{"scope":{"opaque":"private-mcp-output"}}']},
            })
            runtime_db.execute("INSERT INTO problems(id,project,conversation,revision,summary,category,status,created) "
                               "VALUES(?,?,?,?,?,?,?,?)", ("problem", self.project, "sample", 1, "summary", "case", "open", 1))
            for event in (initial, foreign):
                runtime_db.execute("INSERT INTO problem_events(problem,event,role) VALUES(?,?,?)",
                                   ("problem", event["id"], "evidence"))
            runtime_db.execute("INSERT INTO knowledge VALUES(?,?,?,?,?)",
                               (self.project, "knowledge", 1, '{"title":"Public reference"}', 1))
            watermark = runtime_db.execute("SELECT rowid FROM events WHERE id=?", (task["id"],)).fetchone()[0]
            runtime_db.execute("INSERT INTO knowledge_actions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                self.project, "request", "input-digest", "{}", "revoke", "knowledge", 1, "owner", "reason", "[]",
                encode({"event_watermark": watermark}), "{}", "{}", 2,
            ))

        source_events = [tuple(row) for row in runtime_db.execute(
            "SELECT rowid,id,capture_digest,business_digest FROM events WHERE project=? ORDER BY rowid", (self.project,)
        )]
        before = runtime_db.total_changes
        exported = self.export()
        verified = verify_project_archive(self.archive)
        destination = self.root / "evidence.sqlite3"
        restored = restore_project_archive(self.archive, destination)
        self.assertEqual(FORMAT, exported["format"])
        self.assertEqual(self.project, exported["project_id"])
        self.assertEqual(["exported", "verified", "restored"], [item["status"] for item in (exported, verified, restored)])
        self.assertEqual({exported["archive_id"]}, {item["archive_id"] for item in (verified, restored)})
        self.assertTrue(restored["read_only_evidence"])
        self.assertEqual(exported["sha256"], hashlib.sha256(destination.read_bytes()).hexdigest())
        self.assertEqual(1, exported["counts"]["problem_events"])
        self.assertEqual(4, exported["redacted_rows"])

        with closing(sqlite3.connect(destination.as_uri() + "?mode=ro", uri=True)) as db:
            self.assertEqual(source_events, db.execute(
                "SELECT archive_sequence,id,capture_digest,business_digest FROM archive_events ORDER BY archive_sequence"
            ).fetchall())
            rows = dict(db.execute("SELECT id,payload FROM archive_events"))
            self.assertEqual({"goal": "Public goal", "status": "active", "write_version": 1}, json.loads(rows[task["id"]]))
            self.assertEqual({"write_version": 2, "execution_epoch": 9}, json.loads(rows[approval["id"]]))
            self.assertEqual({"tool_name": "mcp__agent_learning__task_update", "tool_response": {"isError": False}},
                             json.loads(rows[tool["id"]]))
            self.assertEqual([(initial["id"],)], db.execute("SELECT event FROM archive_problem_events").fetchall())
            self.assertEqual([(encode({"event_watermark": watermark}),)], db.execute(
                "SELECT before_state FROM archive_knowledge_actions").fetchall())
            self.assertTrue(all(name.startswith("archive_") for name, in db.execute("SELECT name FROM sqlite_schema")))
        for secret in (handle, "private-task", "private-policy", "private-model-endpoint", "unrelated evidence",
                       "private-tool-scope", "private-mcp-output"):
            self.assertNotIn(secret.encode(), destination.read_bytes())
        self.assertEqual(before, runtime_db.total_changes)

    def test_native_private_calls_keep_receipts_and_ordinary_native_evidence(self):
        cases = [
            ("PreToolUse", "mcp__agent-learning_agent_learning__task_update",
             {"scope": {"opaque": "private-native-scope"}}, ""),
            ("PreToolUse", "agent-learning_agent_learning_task_update",
             {"scope": {"opaque": "private-native-registry-id"}}, ""),
            ("PostToolUse", "call_mcp_tool", {"serverName": "agent-learning_agent_learning", "toolName": "learning_panel_direct_action",
                                             "arguments": {"opaque": "private-native-panel"}}, "private-native-error"),
            ("PostToolUse", "call_mcp_tool", {"serverName": "ordinary", "toolName": "task_update",
                                             "arguments": {"summary": "ordinary evidence"}}, "ordinary error"),
        ]
        with closing(Runtime(self.home, config={}, host="antigravity")) as runtime:
            adapter = AntigravityAdapter(runtime, self.workspace, "enforce")
            for step, (kind, tool, args, error) in enumerate(cases):
                raw = {"conversationId": "native-chat", "workspacePaths": [str(self.workspace), str(self.other)],
                       "stepIdx": step, "toolCall": {"name": tool, "args": args}, "error": error}
                adapter.handle(kind, raw)
            source = [tuple(row) for row in runtime.db.execute(
                "SELECT rowid,id,capture_digest,business_digest FROM events "
                "WHERE project=? AND type LIKE 'Antigravity%ToolUse' ORDER BY rowid", (self.project,))]
            self.assertEqual(len(cases), len(source))

        export_project_archive(self.home, self.workspace, self.archive, host="antigravity")
        verified = verify_project_archive(self.archive, require_private_projection=True)
        self.assertEqual(3, verified["redacted_rows"])
        destination = self.root / "native-evidence.sqlite3"
        restore_project_archive(self.archive, destination)
        with closing(sqlite3.connect(destination.as_uri() + "?mode=ro", uri=True)) as db:
            restored = db.execute("SELECT archive_sequence,id,capture_digest,business_digest,redacted,payload FROM archive_events "
                                  "WHERE type LIKE 'Antigravity%ToolUse' ORDER BY archive_sequence").fetchall()
        self.assertEqual(source, [row[:4] for row in restored])
        self.assertEqual([1, 1, 1, 0], [row[4] for row in restored])
        direct, registry, wrapped, ordinary = [json.loads(row[5]) for row in restored]
        self.assertEqual("workspace_association_unknown", direct["reason"])
        self.assertEqual({"name": "mcp__agent-learning_agent_learning__task_update"}, direct["toolCall"])
        self.assertEqual({"name": "agent-learning_agent_learning_task_update"}, registry["toolCall"])
        self.assertEqual({"name": "call_mcp_tool"}, wrapped["toolCall"])
        self.assertIs(wrapped["isError"], True)
        self.assertEqual("ordinary evidence", ordinary["toolCall"]["args"]["arguments"]["summary"])
        self.assertEqual("ordinary error", ordinary["error"])
        for secret in (b"private-native-scope", b"private-native-registry-id", b"private-native-panel", b"private-native-error"):
            self.assertNotIn(secret, destination.read_bytes())

    def test_normalized_wrappers_require_recognizable_private_tool_identity(self):
        with self.runtime.transaction():
            wrapped = self.event(self.project, "PostToolUse", {
                "tool_name": "mcpServer/tool/call", "tool_input": {"server": "agent_learning", "tool": "session_context",
                    "arguments": {"opaque": "private input"}},
                "tool_response": {"isError": False, "text": "private response"},
            })
            legacy = self.event(self.project, "PreToolUse", {"tool_name": "legacy_host_wrapper_task_update",
                                                            "tool_input": {"opaque": "private legacy input"}})
            for name, args in (("outside_tool", {"opaque": "public evidence"}),
                               ("call_mcp_tool", {"tool": "task_update", "arguments": {"opaque": "unknown server"}})):
                self.event(self.project, "PreToolUse", {"tool_name": name, "tool_input": args})
        self.export()
        policy = verify_project_archive(self.archive, require_private_projection=True)
        self.assertEqual(2, policy["redacted_rows"])
        destination = self.root / "normalized-evidence.sqlite3"
        restore_project_archive(self.archive, destination)
        with closing(sqlite3.connect(destination.as_uri() + "?mode=ro", uri=True)) as db:
            evidence = dict(db.execute("SELECT id,payload FROM archive_events"))
        self.assertEqual({"tool_name": "mcpServer/tool/call", "tool_response": {"isError": False}}, json.loads(evidence[wrapped["id"]]))
        self.assertEqual({"tool_name": "legacy_host_wrapper_task_update"}, json.loads(evidence[legacy["id"]]))
        self.assertTrue(any("public evidence" in payload for payload in evidence.values()))
        self.assertTrue(any("unknown server" in payload for payload in evidence.values()))

    def test_strict_verification_rejects_legacy_unprojected_private_events(self):
        with self.runtime.transaction():
            self.event(self.project, "AntigravityPreToolUse", {"toolCall": {"name": "mcp__agent_learning__task_update",
                                                                            "args": {"scope": {"opaque": "legacy scope"}}}})
        self.export()
        destination = self.root / "legacy.sqlite3"
        restore_project_archive(self.archive, destination)
        header, _ = gzip.decompress(self.archive.read_bytes()).split(b"\n", maxsplit=1)
        manifest = json.loads(header)
        manifest["metadata"]["redacted_rows"] = 0
        with closing(sqlite3.connect(destination)) as db, db:
            db.execute("UPDATE archive_manifest SET metadata=?", (encode(manifest["metadata"]),))
            db.execute("UPDATE archive_events SET payload=?, redacted=0 WHERE type='AntigravityPreToolUse'", (
                encode({"toolCall": {"name": "mcp__agent_learning__task_update", "args": {"scope": {"opaque": "legacy scope"}}}}),
            ))
        records = destination.read_bytes()
        manifest.update(database_bytes=len(records), sha256=hashlib.sha256(records).hexdigest())
        self.archive.write_bytes(gzip.compress(encode(manifest).encode() + b"\n" + records))
        self.assertEqual("verified", verify_project_archive(self.archive)["status"])
        self.assertEqual("restored", restore_project_archive(self.archive, self.root / "legacy-recovered.sqlite3")["status"])
        with self.assertRaisesRegex(ContractError, "export it again before sharing"):
            verify_project_archive(self.archive, require_private_projection=True)

    def test_restore_rejects_existing_sqlite_companions(self):
        self.export()
        destination = self.root / "evidence.sqlite3"
        for suffix in ("-wal", "-shm", "-journal"):
            with self.subTest(suffix=suffix):
                companion = destination.with_name(destination.name + suffix)
                companion.write_bytes(b"keep user data")
                with self.assertRaises(ContractError):
                    restore_project_archive(self.archive, destination)
                self.assertEqual(b"keep user data", companion.read_bytes())
                self.assertFalse(destination.exists())
                companion.unlink()

    def test_rejects_corruption_and_does_not_publish_partial_restore(self):
        self.export()
        valid = self.archive.read_bytes()
        destination = self.root / "evidence.sqlite3"
        for corrupted in (valid[:-1], b"not gzip", valid[:-8] + b"0" * 8):
            with self.subTest(corrupted=corrupted[-8:]):
                self.archive.write_bytes(corrupted)
                with self.assertRaises(ContractError):
                    verify_project_archive(self.archive)
                with self.assertRaises(ContractError):
                    restore_project_archive(self.archive, destination)
                self.assertFalse(destination.exists())

    def test_valid_checksum_does_not_allow_a_modified_database_schema(self):
        self.export()
        header, records = gzip.decompress(self.archive.read_bytes()).split(b"\n", maxsplit=1)
        altered = self.root / "altered.sqlite3"
        altered.write_bytes(records)
        with closing(sqlite3.connect(altered)) as db:
            db.execute("CREATE TABLE private_settings(secret TEXT)")
        records = altered.read_bytes()
        manifest = json.loads(header)
        manifest.update(database_bytes=len(records), sha256=hashlib.sha256(records).hexdigest())
        self.archive.write_bytes(gzip.compress(encode(manifest).encode() + b"\n" + records))
        with self.assertRaisesRegex(ContractError, "SQLite structure"):
            verify_project_archive(self.archive)

    def test_rejects_unknown_workspace_missing_runtime_and_existing_destinations(self):
        unknown = self.root / "unknown"
        unknown.mkdir()
        with self.assertRaises(ContractError):
            export_project_archive(self.home, unknown, self.archive)
        missing_home = self.root / "missing"
        with self.assertRaises(ContractError):
            export_project_archive(missing_home, self.workspace, self.archive)
        self.assertFalse(missing_home.exists())
        self.assertFalse(self.archive.exists())
        self.export()
        original = self.archive.read_bytes()
        with self.assertRaises(ContractError):
            self.export()
        with self.assertRaises(ContractError):
            restore_project_archive(self.archive, self.archive)
        with self.assertRaises(ContractError):
            restore_project_archive(self.archive, self.root / "runtime.sqlite3")
        self.assertEqual(original, self.archive.read_bytes())


if __name__ == "__main__":
    unittest.main()
