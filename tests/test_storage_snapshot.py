"""Compressed shared snapshots preserve original SQLite evidence ordering."""
from contextlib import closing
import gzip
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from agent_learning.runtime import ContractError, Runtime
from agent_learning.storage_snapshot import backup_compressed, unpack_compressed_backup


class CompressedStorageSnapshotTests(unittest.TestCase):
    def setUp(self):
        base = Path(__file__).resolve().parents[1] / "build" / "local" / "storage-snapshots"
        base.mkdir(parents=True, exist_ok=True)
        temporary = TemporaryDirectory(dir=base)
        self.addCleanup(temporary.cleanup)
        self.area = Path(temporary.name)
        self.home = self.area / "home"
        self.workspace = self.area / "workspace"
        self.workspace.mkdir()
        config = self.area / "config.json"
        config.write_text('{}', encoding="utf-8")
        environment = patch.dict(os.environ, {"ALP_HOME": str(self.home), "ALP_CONFIG": str(config)})
        environment.start()
        self.addCleanup(environment.stop)
        self.runtime = Runtime(self.home, config={"admin": {"enabled": False}, "scheduler": {"enabled": False},
            "software_updates": {"enabled": False}})
        self.addCleanup(self.runtime.close)
        self.project = self.runtime.project(self.workspace)
        self.archive = self.area / "shared.sqlite3.gz"
        self.restored = self.area / "restored.sqlite3"

    def test_backup_without_runtime_initialization_preserves_wal_rows_and_event_rowids(self):
        first = self.runtime.record_event(self.project, "sample", "Synthetic", {"message": "a"})
        self.runtime.record_event(self.project, "sample", "Synthetic", {"message": "b"})
        self.runtime.db.execute("DELETE FROM events WHERE id=?", (first["id"],))
        other_root = self.area / "other"
        other_root.mkdir()
        other = self.runtime.project(other_root)
        self.runtime.record_event(other, "other", "Synthetic", {"message": "another project"})
        before = [tuple(row) for row in self.runtime.db.execute("SELECT rowid,id,payload FROM events ORDER BY rowid")]
        changes = self.runtime.db.total_changes

        with patch.object(Runtime, "__init__", side_effect=AssertionError("started writable Runtime")):
            snapshot = backup_compressed(self.home, self.archive)
            restored = unpack_compressed_backup(self.archive, self.restored, expected_sha256=snapshot["sha256"])

        self.assertEqual(snapshot["scope"], "shared_database")
        self.assertEqual(restored["scope"], "offline_shared_snapshot")
        self.assertEqual(snapshot["sha256"], restored["sha256"])
        self.assertLess(snapshot["archive_bytes"], snapshot["database_bytes"])
        self.assertEqual(self.runtime.db.total_changes, changes)
        with closing(sqlite3.connect(self.restored.as_uri() + "?mode=ro", uri=True)) as db:
            self.assertEqual(db.execute("SELECT rowid,id,payload FROM events ORDER BY rowid").fetchall(), before)

    def test_invalid_and_mismatched_archives_leave_no_restore_file(self):
        self.archive.write_bytes(gzip.compress(b"not sqlite"))
        with self.assertRaises(ContractError):
            unpack_compressed_backup(self.archive, self.restored)
        self.assertFalse(self.restored.exists())
        self.archive.unlink()
        backup_compressed(self.home, self.archive)
        with self.assertRaisesRegex(ContractError, "SHA-256"):
            unpack_compressed_backup(self.archive, self.restored, expected_sha256="0" * 64)
        self.assertFalse(self.restored.exists())

    def test_snapshot_refuses_overwrite_and_live_restore_target(self):
        self.archive.write_bytes(b"keep me")
        with self.assertRaises(ContractError):
            backup_compressed(self.home, self.archive)
        self.assertEqual(self.archive.read_bytes(), b"keep me")
        with self.assertRaises(ContractError):
            unpack_compressed_backup(self.archive, self.area / "runtime.sqlite3")
        self.assertFalse((self.area / "runtime.sqlite3").exists())

    def test_snapshot_deadline_discards_the_partial_copy(self):
        with patch("agent_learning.storage_snapshot.time.monotonic", side_effect=[0, 301]):
            with self.assertRaisesRegex(ContractError, "time limit"):
                backup_compressed(self.home, self.archive)
        self.assertFalse(self.archive.exists())
        self.assertEqual(backup_compressed(self.home, self.archive)["status"], "backed_up")
