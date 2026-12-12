"""Only synthetic evidence in a disposable store. No service, host or model."""
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import random
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

try:
    import lzma
except ImportError:
    lzma = None

from agent_learning.runtime import ContractError, Runtime
from agent_learning.storage_cleanup_apply import cleanup_diagnostics, restore_diagnostics
from agent_learning.storage_cleanup_preview import preview_cleanup
from agent_learning.storage_project_archive import export_project_archive, restore_project_archive, verify_project_archive
from agent_learning.storage_snapshot import backup_compressed, unpack_compressed_backup


@unittest.skipIf(lzma is None, "Python has no XZ support")
class ColdArchiveTests(unittest.TestCase):
    def setUp(self):
        base = Path(__file__).resolve().parents[1] / "build" / "local" / "storage-xz"
        base.mkdir(parents=True, exist_ok=True)
        directory = tempfile.TemporaryDirectory(dir=base)
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.home = self.root / "home"
        self.workspace = self.root / "test-project"
        self.workspace.mkdir()
        environment = patch.dict(os.environ, {
            "ALP_HOME": str(self.home), "ALP_CONFIG": str(self.root / "config.json"),
            "TMP": directory.name, "TEMP": directory.name, "TMPDIR": directory.name,
        })
        environment.start()
        self.addCleanup(environment.stop)
        tmp = patch.object(tempfile, "tempdir", directory.name)
        tmp.start()
        self.addCleanup(tmp.stop)
        self.r = Runtime(self.home, config={"admin": {"enabled": False}, "scheduler": {"enabled": False}})
        self.addCleanup(self.r.close)
        self.project = self.r.project(self.workspace)
        self.archive = self.root / "offline.xz"
        self.target = self.root / "restored.sqlite3"

    def test_wal_rows_round_trip_without_writer_or_byte_drift(self):
        random_data = random.Random(4).randbytes(120000).hex()
        for index in range(6):
            event = self.r.record_event(self.project, "conversation", "Synthetic", {"index": index})
            self.r.db.execute("UPDATE events SET payload=? WHERE id=?",
                              (json.dumps({"value": random_data, "index": index}), event["id"]))
        changes = self.r.db.total_changes
        with patch.object(Runtime, "__init__", side_effect=AssertionError("unexpected writer")):
            gzip_result = backup_compressed(self.home, self.root / "snapshot.gz")
            result = backup_compressed(self.home, self.archive)
            self.assertEqual(result["format"], "sqlite3+xz")
            self.assertEqual(result["sha256"], gzip_result["sha256"])
            self.assertLess(result["archive_bytes"], gzip_result["archive_bytes"])
            self.assertEqual(result["archive_bytes"], self.archive.stat().st_size)
            renamed = self.archive.rename(self.root / "staged")
            restored = unpack_compressed_backup(renamed, self.target, expected_sha256=result["sha256"])
        self.assertEqual(self.r.db.total_changes, changes)
        self.assertEqual(sha256(self.target.read_bytes()).hexdigest(), restored["sha256"])
        self.assertEqual(restored["sha256"], gzip_result["sha256"])

    def test_no_publication_on_truncation_trailing_data_corruption_or_excessive_dictionary(self):
        result = backup_compressed(self.home, self.archive)
        original = self.archive.read_bytes()
        with patch("agent_learning.storage_compression._XZ_LIMIT", 1024 * 1024):
            with self.assertRaisesRegex(ContractError, "memory limit"):
                unpack_compressed_backup(self.archive, self.target)
        with self.assertRaisesRegex(ContractError, "SHA-256"):
            unpack_compressed_backup(self.archive, self.target, expected_sha256="0" * 64)
        self.assertFalse(self.target.exists())
        for bad in (original[:-1], original + b"\0", original + original, original[:-20] + bytes(20),
                    lzma.compress(lzma.decompress(original), preset=1, check=lzma.CHECK_NONE)):
            self.archive.write_bytes(bad)
            with self.assertRaises(ContractError):
                unpack_compressed_backup(self.archive, self.target, expected_sha256=result["sha256"])
            self.assertFalse(self.target.exists())

    def test_project_archive_validates_privacy_and_original_event_order_after_rename(self):
        task, _ = self.r._event(self.project, "c", "TaskUpdate",
                                {"goal": "公开结论", "status": "active", "scope": {"note": "private-data"}})
        other = self.root / "foreign"
        other.mkdir()
        self.r.record_event(self.r.project(other), "c", "Synthetic", {"note": "foreign-data"})
        result = export_project_archive(self.home, self.workspace, self.archive)
        self.assertEqual(result["compression"], "xz")
        self.assertEqual(result["archive_bytes"], self.archive.stat().st_size)
        renamed = self.archive.rename(self.root / "decrypted")
        verified = verify_project_archive(renamed, require_private_projection=True)
        self.assertEqual(verified["sha256"], result["sha256"])
        restore_project_archive(renamed, self.target)
        self.assertEqual(sha256(self.target.read_bytes()).hexdigest(), result["sha256"])
        with closing(sqlite3.connect(self.target.as_uri() + "?mode=ro", uri=True)) as db:
            rows = db.execute("SELECT archive_sequence,id,payload FROM archive_events ORDER BY archive_sequence").fetchall()
        sequence = self.r.db.execute("SELECT rowid FROM events WHERE id=?", (task["id"],)).fetchone()[0]
        self.assertEqual([(seq, key, json.loads(body)) for seq, key, body in rows],
                         [(sequence, task["id"], {"goal": "公开结论", "status": "active"})])

    def test_diagnostics_verify_before_removal_and_restore_only_with_the_matching_receipt(self):
        db = self.r.db
        cutoff = time.time() - 31 * 86400
        rows = [(self.project, "codex", "c", str(i), cutoff - 200 + i, 1, 0, 1,
                 '{"outside_workspace":1}') for i in range(105)]
        db.executemany("INSERT INTO work_file_observations VALUES(?,?,?,?,?,?,?,?,?)", rows)
        plan = preview_cleanup(db, self.project, cutoff)["work_file_observations"]
        args = dict(retain_days=30, cutoff=cutoff, expected_plan_id=plan["plan_id"], confirm=True)
        with patch("agent_learning.storage_compression._XZ_LIMIT", 1024 * 1024):
            with self.assertRaises(ContractError):
                cleanup_diagnostics(self.home, self.workspace, self.archive, **args)
        self.assertFalse(self.archive.exists())
        self.assertEqual(db.execute("SELECT count(*) FROM work_file_observations").fetchone()[0], len(rows))
        result = cleanup_diagnostics(self.home, self.workspace, self.archive, **args)
        self.assertEqual(result["rows"], plan["batch_rows"])
        self.assertGreater(result["rows"], 0)
        content = self.archive.read_bytes()
        self.assertEqual(json.loads(lzma.decompress(content))["plan_id"], plan["plan_id"])
        self.archive.write_bytes(content[:-1])
        with self.assertRaises(ContractError):
            restore_diagnostics(self.home, self.workspace, self.archive, confirm=True)
        self.archive.write_bytes(content)
        restored = restore_diagnostics(self.home, self.workspace, self.archive, confirm=True)
        self.assertEqual(restored["status"], "restored")
        self.assertCountEqual(rows, [tuple(row) for row in db.execute("SELECT * FROM work_file_observations")])

    def test_gzip_stays_usable_without_optional_xz_module(self):
        path = self.root / "legacy.gz"
        with patch.dict("sys.modules", {"lzma": None}):
            with self.assertRaisesRegex(ContractError, "lzma support"):
                backup_compressed(self.home, self.archive)
            self.assertFalse(self.archive.exists())
            result = backup_compressed(self.home, path)
            self.assertEqual(result["format"], "sqlite3+gzip")
            recovered = unpack_compressed_backup(path, self.target)
            self.assertEqual(recovered["sha256"], result["sha256"])
