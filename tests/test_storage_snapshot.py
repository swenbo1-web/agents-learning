"""Compressed shared snapshots preserve original SQLite evidence ordering."""
from contextlib import closing, contextmanager
import gzip
from hashlib import sha256
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agent_learning.runtime import ContractError, Runtime
from agent_learning.storage_snapshot import backup_compressed, unpack_compressed_backup
from agent_learning.workspace_links import open_workspace_link_view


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

    def test_copy_pins_a_wal_snapshot_while_other_connections_commit(self):
        self.runtime.record_event(self.project, "fixture", "BeforeBackup", {"message": "keep this"})
        committed = []

        @contextmanager
        def interleaved_view(*args, **kwargs):
            with open_workspace_link_view(*args, **kwargs) as view:
                def backup(target, *, pages, progress, sleep):
                    def on_step(status, remaining, total):
                        if remaining:
                            event = self.runtime.record_event(self.project, "fixture", "DuringBackup",
                                                              {"commit": len(committed)})
                            committed.append(event["id"])
                        progress(status, remaining, total)

                    view.db.backup(target, pages=pages, progress=on_step, sleep=sleep)

                yield SimpleNamespace(db=SimpleNamespace(execute=view.db.execute, backup=backup))

        with patch("agent_learning.storage_snapshot.open_workspace_link_view", interleaved_view), \
                patch("agent_learning.storage_snapshot._BACKUP_SECONDS", 5):
            backup = backup_compressed(self.home, self.archive)
        self.assertGreaterEqual(len(committed), 1)
        unpack_compressed_backup(self.archive, self.restored, expected_sha256=backup["sha256"])
        with closing(sqlite3.connect(self.restored.as_uri() + "?mode=ro", uri=True)) as db:
            self.assertEqual(db.execute("SELECT type FROM events ORDER BY rowid").fetchall(), [("BeforeBackup",)])
        self.assertEqual(self.runtime.db.execute("SELECT COUNT(*) FROM events WHERE type='DuringBackup'").fetchone()[0],
                         len(committed))

    def test_restore_rejects_preexisting_and_late_sqlite_companions(self):
        backup_compressed(self.home, self.archive)
        for suffix in ("-wal", "-shm", "-journal"):
            with self.subTest(suffix=suffix):
                sidecar = self.restored.with_name(self.restored.name + suffix)
                sidecar.write_bytes(b"owned by another database")
                with self.assertRaisesRegex(ContractError, "sidecar files"):
                    unpack_compressed_backup(self.archive, self.restored)
                self.assertFalse(self.restored.exists())
                self.assertEqual(sidecar.read_bytes(), b"owned by another database")
                sidecar.unlink()

        late_sidecar = self.restored.with_name(self.restored.name + "-wal")

        def validate_and_create_sidecar(_path):
            late_sidecar.write_bytes(b"arrived while validation ran")
            return 25

        with patch("agent_learning.storage_snapshot._sqlite_snapshot", side_effect=validate_and_create_sidecar):
            with self.assertRaisesRegex(ContractError, "sidecar files"):
                unpack_compressed_backup(self.archive, self.restored)
        self.assertFalse(self.restored.exists())
        self.assertEqual(late_sidecar.read_bytes(), b"arrived while validation ran")

    def test_foreign_sqlite_with_matching_checksum_and_version_is_rejected(self):
        foreign = self.area / "foreign.sqlite3"
        with closing(sqlite3.connect(foreign)) as db:
            db.execute("CREATE TABLE projects(id INTEGER)")
            db.execute("PRAGMA user_version=25")
        raw = foreign.read_bytes()
        self.archive.write_bytes(gzip.compress(raw))
        with self.assertRaisesRegex(ContractError, "supported Agent Learning database"):
            unpack_compressed_backup(self.archive, self.restored, expected_sha256=sha256(raw).hexdigest())
        self.assertFalse(self.restored.exists())

    def test_restore_rejects_extra_bytes_and_corrupt_index_pages(self):
        backup_compressed(self.home, self.archive)
        raw = gzip.decompress(self.archive.read_bytes())
        reference = self.area / "reference.sqlite3"
        reference.write_bytes(raw)
        with closing(sqlite3.connect(reference.as_uri() + "?mode=ro&immutable=1", uri=True)) as copy:
            page_size = copy.execute("PRAGMA page_size").fetchone()[0]
            index_page = copy.execute(
                "SELECT rootpage FROM sqlite_schema WHERE name='review_receipts_candidate_origin'").fetchone()[0]
        damaged = bytearray(raw)
        damaged[(index_page - 1) * page_size] = 0
        for contents, error in ((raw + b"trailing bytes", "SQLite page count"),
                                (damaged, "SQLite integrity check")):
            with self.subTest(error=error):
                self.archive.write_bytes(gzip.compress(contents))
                with self.assertRaisesRegex(ContractError, error):
                    unpack_compressed_backup(self.archive, self.restored, expected_sha256=sha256(contents).hexdigest())
                self.assertFalse(self.restored.exists())

    def test_legacy_restore_does_not_accept_other_unsafe_schema(self):
        backup_compressed(self.home, self.archive)
        raw = gzip.decompress(self.archive.read_bytes())
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("CREATE TABLE probe(body TEXT)")
            try:
                db.execute("CREATE INDEX probe_json ON probe(json_extract(body,'$.title'))")
            except sqlite3.OperationalError as exc:
                self.assertIn("unsafe use of json_extract()", str(exc))
            else:
                self.skipTest("SQLite already permits the built-in JSON functions in untrusted indexes")

        changes = (
            ("CREATE INDEX extra_json ON review_receipts(json_extract(response,'$.candidate_id'))",),
            ("DROP INDEX review_receipts_candidate_origin",
             "CREATE INDEX review_receipts_candidate_origin "
             "ON review_receipts(project,json_extract(response,'$.changed_field'),created DESC) "
             "WHERE decision='candidate'"),
            ("CREATE VIRTUAL TABLE extra_fts USING fts5(body)",),
            ("CREATE TABLE extra_generated(body TEXT, title AS (json_extract(body,'$.title')))",),
        )
        source = self.area / "modified.sqlite3"
        for ddl in changes:
            with self.subTest(ddl=ddl):
                source.write_bytes(raw)
                with closing(sqlite3.connect(source)) as db:
                    for statement in ddl:
                        db.execute(statement)
                self.archive.write_bytes(gzip.compress(source.read_bytes()))
                with self.assertRaisesRegex(ContractError, "unsupported SQLite schema object"):
                    unpack_compressed_backup(self.archive, self.restored)
                self.assertFalse(self.restored.exists())
