"""Offline compaction keeps physical replay positions and never publishes a bad copy."""
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from agent_learning.runtime import ContractError, Runtime
from agent_learning.storage_compaction import compact_snapshot_copy
from agent_learning.storage_snapshot import backup_compressed, unpack_compressed_backup


class CompactionEngineTests(unittest.TestCase):
    def test_old_engine_has_a_clear_diagnostic(self):
        with patch("agent_learning.storage_compaction.sqlite3.sqlite_version_info", (3, 40, 1)):
            with self.assertRaisesRegex(ContractError, "requires SQLite 3.45 or newer"):
                compact_snapshot_copy("unused.sqlite3", "unused-destination.sqlite3", expected_sha256="0" * 64)


@unittest.skipIf(sqlite3.sqlite_version_info < (3, 45), "SQLite JSON indexes require a newer engine for compaction")
class OfflineCompactionTests(unittest.TestCase):
    def setUp(self):
        base = Path(__file__).resolve().parents[1] / "build" / "local" / "storage-compaction"
        base.mkdir(parents=True, exist_ok=True)
        temporary = TemporaryDirectory(dir=base)
        self.addCleanup(temporary.cleanup)
        area = Path(temporary.name)
        self.home = area / "home"
        self.source = area / "restored.sqlite3"
        self.target = area / "compacted.sqlite3"
        with closing(Runtime(self.home, config={"scheduler": {"enabled": False}})) as runtime:
            workspace = area / "workspace"
            workspace.mkdir()
            project = runtime.project(workspace)
            old = runtime.record_event(project, "conversation", "Synthetic", {})
            runtime.db.execute("UPDATE events SET payload=? WHERE id=?", ('"' + 'x' * 500_000 + '"', old["id"]))
            runtime.record_event(project, "conversation", "Synthetic", {"body": "keep"})
            runtime.db.execute("DELETE FROM events WHERE id=?", (old["id"],))
            self.rows = [tuple(row) for row in runtime.db.execute("SELECT rowid,id,payload FROM events ORDER BY rowid")]
        archive = area / "snapshot.gz"
        snapshot = backup_compressed(self.home, archive)
        self.digest = unpack_compressed_backup(archive, self.source, expected_sha256=snapshot["sha256"])["sha256"]

    def test_publish_verified_smaller_copy_with_replay_positions(self):
        result = compact_snapshot_copy(self.source, self.target, expected_sha256=self.digest)
        self.assertEqual(result["status"], "compacted")
        self.assertGreater(result["saved_bytes"], 0)
        self.assertEqual(sha256(self.source.read_bytes()).hexdigest(), self.digest)
        self.assertEqual(sha256(self.target.read_bytes()).hexdigest(), result["sha256"])
        with closing(sqlite3.connect(self.target.as_uri() + "?mode=ro", uri=True)) as db:
            self.assertEqual(db.execute("SELECT rowid,id,payload FROM events ORDER BY rowid").fetchall(), self.rows)

    def test_refuse_live_paths_sidecars_and_mismatched_source(self):
        with self.assertRaisesRegex(ContractError, "offline"):
            compact_snapshot_copy(self.home / "runtime.sqlite3", self.target, expected_sha256=self.digest)
        with self.assertRaisesRegex(ContractError, "SHA-256"):
            compact_snapshot_copy(self.source, self.target, expected_sha256="0" * 64)
        self.source.with_suffix(".sqlite3-wal").touch()
        with self.assertRaisesRegex(ContractError, "sidecar"):
            compact_snapshot_copy(self.source, self.target, expected_sha256=self.digest)
        self.assertFalse(self.target.exists())

    def test_failure_to_verify_never_publishes(self):
        with patch("agent_learning.storage_compaction._verify_copy", side_effect=ContractError("changed row")):
            with self.assertRaisesRegex(ContractError, "changed row"):
                compact_snapshot_copy(self.source, self.target, expected_sha256=self.digest)
        self.assertFalse(self.target.exists())
