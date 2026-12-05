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
