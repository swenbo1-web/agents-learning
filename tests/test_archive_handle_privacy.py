"""Named Hook credentials stay outside the shared project evidence archive."""
from contextlib import closing, redirect_stderr
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from agent_learning import storage_cloud
from agent_learning.cli import main
from agent_learning.runtime import ContractError, Runtime, encode
from agent_learning.storage_project_archive import export_project_archive, restore_project_archive, verify_project_archive


class ArchiveHandlePrivacyTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="archive-handle-privacy-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.home = self.root / "home"
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        (self.workspace / ".git").mkdir()
        environment = patch.dict(os.environ, {
            "ALP_HOME": str(self.home), "ALP_CONFIG": str(self.root / "config.json"),
            "ALP_RUNTIME_STORE": str(self.root / "runtime-releases"), "CODEX_HOME": str(self.root / "codex-home"),
            "TMP": str(self.root), "TEMP": str(self.root), "TMPDIR": str(self.root),
        })
        self.addCleanup(environment.stop)
        environment.start()
        temporary_root = patch.object(tempfile, "tempdir", str(self.root))
        self.addCleanup(temporary_root.stop)
        temporary_root.start()
        self.runtime = Runtime(self.home, config={})
        self.addCleanup(self.runtime.close)
        project = self.runtime.project(self.workspace)
        self.handle = self.runtime.register_context(project, "privacy-test")["context_handle"]
        self.bundle = self.root / "project.gz"

    def record_stdout(self, key, value):
        self.runtime.handle_hook({"hook_event_name": "PostToolUse", "session_id": "privacy-test",
            "cwd": str(self.workspace), "tool_use_id": key, "tool_name": "exec_command",
            "tool_response": {"exit_code": 0, "label": key, "stdout": value}})

    def test_hook_stdout_masks_quoted_and_escaped_handles_without_removing_other_output(self):
        json_output = encode({"context_handle": self.handle, "result": "checked successfully"})
        escaped_output = encode(encode({"parentContextHandle": self.handle, "status": "complete"}))
        ordinary_output = encode({"checksum": "b" * 32, "context_handle_label": "c" * 32})
        self.record_stdout("json", json_output)
        self.record_stdout("escaped", escaped_output)
        self.record_stdout("plain", f"hook returned context_handle={self.handle} completed")
        self.record_stdout("ordinary", ordinary_output)
        source = [tuple(row) for row in self.runtime.db.execute(
            "SELECT rowid,capture_digest,business_digest FROM events WHERE type='PostToolUse' ORDER BY rowid")]
        self.assertTrue(all(self.handle not in payload for (payload,) in self.runtime.db.execute(
            "SELECT payload FROM events WHERE type='PostToolUse'")))

        export_project_archive(self.home, self.workspace, self.bundle)
        verified = verify_project_archive(self.bundle, require_private_projection=True)
        self.assertEqual(0, verified["redacted_rows"])
        destination = self.root / "restored.sqlite3"
        restore_project_archive(self.bundle, destination)
        with closing(sqlite3.connect(destination.as_uri() + "?mode=ro", uri=True)) as db:
            rows = db.execute("SELECT archive_sequence,capture_digest,business_digest,payload FROM archive_events "
                              "WHERE type='PostToolUse' ORDER BY archive_sequence").fetchall()
        self.assertEqual(source, [row[:3] for row in rows])
        evidence = [json.loads(row[3])["tool_response"] for row in rows]
        outputs = {item["label"]: item["stdout"] for item in evidence}
        self.assertEqual(json_output.replace(self.handle, "[REDACTED]"), outputs["json"])
        self.assertEqual(escaped_output.replace(self.handle, "[REDACTED]"), outputs["escaped"])
        self.assertEqual("hook returned context_handle=[REDACTED] completed", outputs["plain"])
        self.assertEqual(ordinary_output, outputs["ordinary"])
        self.assertNotIn(self.handle.encode(), destination.read_bytes())

    def test_old_unlabelled_values_are_masked_from_project_and_clipped_evidence(self):
        obsolete, unrelated = "d" * 32, "e" * 32
        self.record_stdout("known-only", f"a result containing {self.handle} and {unrelated}")
        self.record_stdout("clipped-only", f"head\n...[truncated]...\ntail value {obsolete}")
        project = self.runtime.project(self.workspace)
        problem = self.runtime.feedback(project, "privacy-test", f"copied legacy value {self.handle}")
        # Simulate a pre-redaction record whose environment handle has expired.
        self.runtime.db.execute("UPDATE events SET payload=? WHERE project=? AND type='PostToolUse' "
            "AND json_extract(payload,'$.tool_response.label')='clipped-only'", (encode({
                "tool_name": "exec_command", "tool_response": {"label": "clipped-only",
                    "stdout": f"head\n...[truncated]...\ntail value {obsolete}",
                    "environment": {"ALP_CONTEXT_HANDLE": obsolete, "result": "keep"}}}), project))
        export_project_archive(self.home, self.workspace, self.bundle)
        self.assertEqual("verified", verify_project_archive(self.bundle, require_private_projection=True)["status"])
        destination = self.root / "clipped.sqlite3"
        restore_project_archive(self.bundle, destination)
        with closing(sqlite3.connect(destination)) as db:
            evidence = [json.loads(text)["tool_response"] for (text,) in db.execute(
                "SELECT payload FROM archive_events WHERE type='PostToolUse' ORDER BY archive_sequence")]
            stdout = {item["label"]: item["stdout"] for item in evidence}
            self.assertEqual(f"a result containing [REDACTED] and {unrelated}", stdout["known-only"])
            self.assertEqual("head\n...[truncated]...\ntail value [REDACTED]", stdout["clipped-only"])
            self.assertEqual({"ALP_CONTEXT_HANDLE": "[REDACTED]", "result": "keep"}, evidence[1]["environment"])
            self.assertEqual(("copied legacy value [REDACTED]",), db.execute(
                "SELECT summary FROM archive_problems WHERE id=?", (problem["id"],)).fetchone())

    def test_old_unredacted_first_row_fails_strict_validation_before_encryption(self):
        self.record_stdout("first", "first output")
        self.record_stdout("later", "keep the cursor open on the first row")
        export_project_archive(self.home, self.workspace, self.bundle)
        header, records = gzip.decompress(self.bundle.read_bytes()).split(b"\n", maxsplit=1)
        leaks = (
            {"tool_name": "exec_command", "tool_response": {"exit_code": 0,
                "stdout": encode(encode({"context_handle": self.handle}))}},
            {"tool_name": "exec_command", "tool_response": {"stdout":
                f'header\n...[truncated]...\nresult {self.handle}'}, "unrelated_id": "f" * 32},
            {"tool_name": "exec_command", "tool_response": {"stdout":
                encode({"nested": encode(encode(encode({"ALP_CONTEXT_HANDLE": self.handle})))})}},
            {"tool_name": "exec_command", "tool_response": {"stdout":
                r'{\u0022ALP_CONTEXT_HANDLE\u0022: \u0022' + self.handle + r'\u0022}'}},
            {"toolCall": {"name": "mcp__agent_learning__task_update", "args": {"scope": {"opaque": "private scope"}}}},
        )
        for i, payload in enumerate(leaks):
            with self.subTest(first_row=i):
                database = self.root / f"old-{i}.sqlite3"
                database.write_bytes(records)
                with closing(sqlite3.connect(database)) as db, db:
                    db.execute("UPDATE archive_events SET payload=? WHERE archive_sequence=(SELECT MIN(archive_sequence) "
                               "FROM archive_events WHERE type='PostToolUse')", (encode(payload),))
                content = database.read_bytes()
                manifest = json.loads(header)
                manifest.update(database_bytes=len(content), sha256=hashlib.sha256(content).hexdigest())
                legacy = self.root / f"old-{i}.gz"
                legacy.write_bytes(gzip.compress(encode(manifest).encode() + b"\n" + content))
                self.assertEqual("verified", verify_project_archive(legacy)["status"])
                with self.assertRaisesRegex(ContractError, "export it again before sharing"):
                    verify_project_archive(legacy, require_private_projection=True)

                stderr = io.StringIO()
                target = self.root / f"old-{i}.age"
                with patch.object(storage_cloud, "_age_binary") as age, redirect_stderr(stderr):
                    self.assertEqual(1, main(["storage-project-seal", str(legacy), str(target),
                                              "--recipient", "age1" + "a" * 58]))
                age.assert_not_called()
                self.assertIn("export it again before sharing", json.loads(stderr.getvalue())["reason"])
                self.assertFalse(target.exists())
                self.assertEqual([], list(self.root.glob("alp-verify-*")))

    def test_legacy_archive_audits_work_history_summaries_and_file_evidence(self):
        project = self.runtime.project(self.workspace)
        with self.runtime.transaction():
            self.runtime.db.execute("INSERT INTO work_memories(project,id,event_id,revision,body,source_hash,workspace_key,"
                                    "conversation,created) VALUES(?,?,NULL,1,?,?,?, ?,1)",
                                    (project, "memory", '{"summary":"ordinary work history"}', "sha", "checkout", "privacy-test"))
            self.runtime.db.execute("INSERT INTO problems(id,project,conversation,revision,summary,category,status,created) "
                                    "VALUES(?,?,?,1,?,'operation','open',1)",
                                    ("problem", project, "privacy-test", "ordinary project summary"))
            self.runtime.db.execute("INSERT INTO history_materials(id,project,source_key,content_hash,body,created) "
                                    "VALUES(?,?,?,?,?,1)", ("material", project, "README.md", "hash", '{"body":"public file"}'))
        export_project_archive(self.home, self.workspace, self.bundle)
        self.assertEqual("verified", verify_project_archive(self.bundle, require_private_projection=True)["status"])
        header, records = gzip.decompress(self.bundle.read_bytes()).split(b"\n", maxsplit=1)
        quoted = encode({"parent_context_handle": self.handle, "result": "ordinary evidence remains"})
        updates = (
            ("UPDATE archive_work_memories SET body=?", encode({"excerpt": quoted})),
            ("UPDATE archive_problems SET summary=?", "private legacy output\0" + quoted),
            ("UPDATE archive_history_materials SET body=?", encode({"text": encode(quoted)})),
        )
        for i, (statement, payload) in enumerate(updates):
            with self.subTest(table=i):
                database = self.root / f"legacy-content-{i}.sqlite3"
                database.write_bytes(records)
                manifest = json.loads(header)
                manifest["metadata"]["format"] = "agent-learning-project-archive-v1"
                manifest["metadata"]["counts"].pop("candidate_reference_feedback")
                with closing(sqlite3.connect(database)) as db, db:
                    db.execute("DROP TABLE archive_candidate_reference_feedback")
                    db.execute("PRAGMA user_version=1")
                    db.execute("UPDATE archive_manifest SET metadata=?", (encode(manifest["metadata"]),))
                    db.execute(statement, (payload,))
                content = database.read_bytes()
                manifest.update(database_bytes=len(content), sha256=hashlib.sha256(content).hexdigest())
                archive = self.root / f"legacy-content-{i}.gz"
                archive.write_bytes(gzip.compress(encode(manifest).encode() + b"\n" + content))
                self.assertEqual("verified", verify_project_archive(archive)["status"])
                with self.assertRaisesRegex(ContractError, "exposed context handle; export it again"):
                    verify_project_archive(archive, require_private_projection=True)
                self.assertEqual([], list(self.root.glob("alp-verify-*")))


if __name__ == "__main__":
    unittest.main()
