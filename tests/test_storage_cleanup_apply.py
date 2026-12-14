"""Validate explicit maintenance, recovery and replay against an isolated store."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import gzip
import os
import sqlite3
import tempfile
from threading import Barrier
import time
import unittest
from unittest.mock import patch

from agent_learning.runtime import ContractError, Runtime
from agent_learning import storage_cleanup_apply
from agent_learning.storage_cleanup_apply import cleanup_diagnostics, restore_diagnostics
from agent_learning.storage_cleanup_preview import preview_cleanup
from agent_learning.work_file_diagnostics import summary


class StorageCleanupApplyTests(unittest.TestCase):
    def setUp(self):
        area = Path(__file__).resolve().parents[1] / "build" / "local" / "diagnostic-maintenance"
        area.mkdir(parents=True, exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=area)
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.home, self.workspace, self.foreign_workspace = root / "home", root / "one", root / "two"
        self.workspace.mkdir()
        self.foreign_workspace.mkdir()
        config = root / "config.json"
        config.write_text("{}", encoding="utf-8")
        extra = {"ALP_HOME": str(self.home), "ALP_CONFIG": str(config)}
        tmp = root / "tmp"
        tmp.mkdir()
        extra.update({name: str(tmp) for name in ("TMP", "TEMP", "TMPDIR")})
        isolated = patch.dict(os.environ, extra)
        isolated.start()
        self.addCleanup(isolated.stop)
        self.runtime = Runtime(self.home, config={"admin": {"enabled": False},
            "scheduler": {"enabled": False}, "software_updates": {"enabled": False}})
        self.addCleanup(self.runtime.close)
        self.db = self.runtime.db
        self.project = self.runtime.project(self.workspace)
        self.foreign = self.runtime.project(self.foreign_workspace)
        self.cutoff = time.time() - 31 * 86400
        self.archive = root / "file-diagnostics.json.gz"
        self.rows = [(self.project, "codex", "c", str(i), self.cutoff - 200 + i, 1, 0, 1,
                      '{"outside_workspace":1}') for i in range(105)]
        self.db.executemany("INSERT INTO work_file_observations VALUES(?,?,?,?,?,?,?,?,?)", self.rows)
        self.db.execute("INSERT INTO work_file_observations VALUES(?,?,?,?,?,?,?,?,?)",
                        (self.foreign, *self.rows[0][1:]))
        self.runtime.record_event(self.project, "c", "Synthetic", {"proof": "authority retained"})

    def observations(self, project=None):
        return [tuple(row) for row in self.db.execute("SELECT * FROM work_file_observations WHERE project=? "
                "ORDER BY created,event_id", (project or self.project,))]

    def plan(self):
        return preview_cleanup(self.db, self.project, self.cutoff)["work_file_observations"]

    def apply(self, plan_id=None, **overrides):
        flags = {"expected_plan_id": plan_id or self.plan()["plan_id"], "retain_days": 30,
                 "cutoff": self.cutoff, "confirm": True}
        flags.update(overrides)
        return cleanup_diagnostics(self.home, self.workspace, self.archive, **flags)

    def restore(self, workspace=None):
        return restore_diagnostics(self.home, workspace or self.workspace, self.archive, confirm=True)

    def test_backup_apply_and_restore_keep_views_authority_and_old_replay(self):
        before = [tuple(row) for row in self.db.execute("SELECT rowid,* FROM events ORDER BY rowid")]
        recent = summary(self.runtime, self.project, host="codex", conversation="c", limit=100)
        foreign_before = self.observations(self.foreign)
        plan = self.plan()
        self.assertEqual(plan["batch_rows"], 4)
        self.assertEqual(plan["remaining_rows"], 0)

        with patch.object(Runtime, "__init__", side_effect=AssertionError("started writable Runtime")):
            cleaned = self.apply(plan["plan_id"])
        self.assertEqual(cleaned["status"], "cleaned")
        self.assertEqual(cleaned["rows"], 4)
        self.assertIsNone(cleaned["filesystem_reclaim_bytes"])
        self.assertTrue(self.archive.is_file())
        self.assertEqual(self.observations(), self.rows[4:])
        self.assertEqual(self.observations(self.foreign), foreign_before)
        self.assertEqual(summary(self.runtime, self.project, host="codex", conversation="c", limit=100), recent)
        self.assertEqual([tuple(row) for row in self.db.execute("SELECT rowid,* FROM events ORDER BY rowid")], before)
        self.assertEqual(self.apply(plan["plan_id"])["status"], "already_cleaned")

        # Raw legacy inserts exercise the durable fence shared with old binaries.
        delayed = self.db.execute("INSERT OR IGNORE INTO work_file_observations VALUES(?,?,?,?,?,?,?,?,?)", self.rows[0])
        self.assertEqual(delayed.rowcount, 0)
        untouched = (self.project, "dsh", "same_old_time", *self.rows[0][3:])
        self.assertEqual(self.db.execute("INSERT INTO work_file_observations VALUES(?,?,?,?,?,?,?,?,?)",
                                        untouched).rowcount, 1)
        self.assertEqual(self.restore()["status"], "restored")
        self.assertEqual(self.restore()["status"], "already_restored")
        self.assertEqual(self.apply(plan["plan_id"])["status"], "already_restored")
        self.assertCountEqual(self.observations(), self.rows + [untouched])
        self.assertEqual(self.db.execute("PRAGMA user_version").fetchone()[0], 27)

    def test_changed_preview_never_removes_rows_or_creates_archive(self):
        earlier = self.plan()["plan_id"]
        self.db.execute("UPDATE work_file_observations SET reasons='{}' WHERE project=? AND event_id='0'", (self.project,))
        with self.assertRaisesRegex(ContractError, "preview changed"):
            self.apply(earlier)
        self.assertFalse(self.archive.exists())
        self.assertEqual(len(self.observations()), 105)

    def test_failure_during_deletion_retains_verified_archive_and_rolls_back_ledger(self):
        plan_id = self.plan()["plan_id"]
        self.db.execute("CREATE TRIGGER fixture_abort BEFORE DELETE ON work_file_observations "
                        "BEGIN SELECT RAISE(ABORT, 'fixture rollback'); END")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "fixture rollback"):
            self.apply(plan_id)
        self.assertEqual(self.observations(), self.rows)
        self.assertTrue(self.archive.is_file())
        self.assertIsNone(self.db.execute("SELECT 1 FROM sqlite_schema WHERE name='storage_file_diagnostic_batches'").fetchone())
        with self.assertRaisesRegex(ContractError, "cleanup receipt"):
            self.restore()
        saved = self.archive.read_bytes()
        self.db.execute("DROP TRIGGER fixture_abort")
        with patch.object(storage_cleanup_apply, "_publish_archive", side_effect=AssertionError("replaced archive")):
            self.assertEqual(self.apply(plan_id)["status"], "cleaned")
        self.assertEqual(self.archive.read_bytes(), saved)
        self.assertEqual(self.observations(), self.rows[4:])
        self.assertEqual(self.restore()["status"], "restored")

    def test_retry_preserves_different_archive_and_rejects_changed_plan(self):
        earlier = self.plan()["plan_id"]
        with patch.object(storage_cleanup_apply, "_write_project", side_effect=sqlite3.OperationalError("locked")):
            with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                self.apply(earlier)
        saved = self.archive.read_bytes()
        self.db.execute("UPDATE work_file_observations SET reasons='{}' WHERE project=? AND event_id='0'", (self.project,))
        with self.assertRaisesRegex(ContractError, "preview changed"):
            self.apply(earlier)
        with self.assertRaisesRegex(ContractError, "existing diagnostic archive does not match"):
            self.apply()
        self.assertEqual(self.archive.read_bytes(), saved)
        self.assertEqual(len(self.observations()), len(self.rows))

    def test_concurrent_publishers_reuse_the_same_archive_and_receipt(self):
        plan_id = self.plan()["plan_id"]
        before_foreign = self.observations(self.foreign)
        link = os.link
        ready = Barrier(2)

        def publish_at_same_time(source, target):
            ready.wait(timeout=5)
            return link(source, target)

        with patch.object(storage_cleanup_apply.os, "link", side_effect=publish_at_same_time) as publish:
            with ThreadPoolExecutor(max_workers=2) as pool:
                requests = [pool.submit(self.apply, plan_id) for _ in range(2)]
                results = [request.result(timeout=10) for request in requests]
        self.assertEqual(publish.call_count, 2)
        self.assertCountEqual([result["status"] for result in results], ["cleaned", "already_cleaned"])
        self.assertEqual([result["rows"] for result in results], [4, 4])
        self.assertEqual(self.observations(), self.rows[4:])
        self.assertEqual(self.observations(self.foreign), before_foreign)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM storage_file_diagnostic_batches").fetchone()[0], 1)
        self.assertEqual(list(self.archive.parent.glob(".diagnostics-*")), [])
        self.assertEqual(self.restore()["status"], "restored")
        self.assertEqual(self.observations(), self.rows)

    def test_concurrent_publish_of_different_valid_archive_is_rejected(self):
        plan_id = self.plan()["plan_id"]
        other_archive = self.archive.with_name("competing-diagnostics.json.gz")
        other_cutoff = self.rows[3][4]
        other_plan = preview_cleanup(self.db, self.project, other_cutoff)["work_file_observations"]
        self.assertEqual(other_plan["batch_rows"], 3)
        storage_cleanup_apply._publish_archive(other_archive, self.project, other_cutoff,
                                               other_plan["plan_id"], self.rows[:3])
        expected = other_archive.read_bytes()
        link = os.link

        def publish_different_archive_first(source, target):
            link(other_archive, target)
            return link(source, target)

        with patch.object(storage_cleanup_apply.os, "link", side_effect=publish_different_archive_first):
            with self.assertRaisesRegex(ContractError, "existing diagnostic archive does not match"):
                self.apply(plan_id)
        self.assertEqual(self.archive.read_bytes(), expected)
        self.assertTrue(self.archive.samefile(other_archive))
        self.assertEqual(self.observations(), self.rows)
        self.assertIsNone(self.db.execute("SELECT 1 FROM sqlite_schema WHERE name='storage_file_diagnostic_batches'").fetchone())

    def test_full_batch_rechecks_boundary_ties_even_after_publication(self):
        # 999 older rows, then three tied candidates before the protected window.
        with self.runtime.transaction():
            self.db.executemany("INSERT INTO work_file_observations VALUES(?,?,?,?,?,?,?,?,?)", (
                (self.project, "codex", "c", f"old-{i}", self.cutoff - 1500 + i, 1, 0, 1, "{}")
                for i in range(999)))
            self.db.execute("UPDATE work_file_observations SET created=? WHERE project=? AND event_id IN ('0','1','2')",
                            (self.cutoff - 200.25, self.project))
        plan = self.plan()
        self.assertEqual(plan["batch_rows"], 1000)
        publish = storage_cleanup_apply._publish_archive

        def add_earlier_tie(*args):
            checksum = publish(*args)
            self.db.execute("INSERT INTO work_file_observations VALUES(?,?,?,?,?,?,?,?,?)",
                            (self.project, "codex", "c", "-1", self.cutoff - 200.25, 1, 0, 1, "{}"))
            return checksum

        with patch.object(storage_cleanup_apply, "_publish_archive", side_effect=add_earlier_tie):
            with self.assertRaisesRegex(ContractError, "preview changed"):
                self.apply(plan["plan_id"])
        self.assertEqual(len(self.observations()), 1105)
        self.db.execute("DELETE FROM work_file_observations WHERE project=? AND event_id='-1'", (self.project,))
        self.assertEqual(self.apply(plan["plan_id"])["status"], "cleaned")
        self.assertEqual([row[3] for row in self.observations()][:2], ["1", "2"])
        self.assertEqual(self.restore()["status"], "restored")
        self.assertEqual(self.plan(), plan)

    def test_short_batch_rechecks_the_full_retention_period(self):
        publish = storage_cleanup_apply._publish_archive
        # A different owner can add an eligible row later than every previewed row.
        def add_later_owner(*args):
            checksum = publish(*args)
            with self.runtime.transaction():
                self.db.executemany("INSERT INTO work_file_observations VALUES(?,?,?,?,?,?,?,?,?)", (
                    (self.project, "dsh", "other", str(i), self.cutoff - 1 + i, 1, 0, 1, "{}")
                    for i in range(102)))
            return checksum

        with patch.object(storage_cleanup_apply, "_publish_archive", side_effect=add_later_owner):
            with self.assertRaisesRegex(ContractError, "preview changed"):
                self.apply()
        self.assertEqual(len(self.observations()), 207)

    def test_capture_repair_queued_during_archive_preparation_blocks_retirement(self):
        publish = storage_cleanup_apply._publish_archive

        def queue_after_archive(*args):
            checksum = publish(*args)
            self.db.execute("INSERT INTO work_capture_pending "
                            "(project,event_id,checkout_key,workspace,capture_digest,capture,created) "
                            "VALUES(?,?,?,?,?,?,?)", (self.project, "0", "one", str(self.workspace),
                                                        "proof", "{}", self.cutoff))
            return checksum

        with patch.object(storage_cleanup_apply, "_publish_archive", side_effect=queue_after_archive):
            with self.assertRaisesRegex(ContractError, "preview changed"):
                self.apply()
        self.assertEqual(self.observations(), self.rows)
        self.assertTrue(self.archive.is_file())
        self.assertEqual(self.plan()["batch_rows"], 3)

    def test_wrong_project_or_tampered_archive_cannot_restore(self):
        self.apply()
        with self.assertRaisesRegex(ContractError, "another project"):
            self.restore(self.foreign_workspace)
        raw = gzip.decompress(self.archive.read_bytes())
        self.archive.write_bytes(gzip.compress(raw.replace(b"outside_workspace", b"changed_fields")))
        with self.assertRaisesRegex(ContractError, "match its plan"):
            self.restore()
        self.assertEqual(self.observations(), self.rows[4:])

    def test_restore_never_replaces_conflicting_observation(self):
        self.apply()
        self.db.execute("DROP TRIGGER storage_preserve_file_diagnostic_replay")
        conflicting = (*self.rows[3][:-1], "{}")
        self.db.execute("INSERT INTO work_file_observations VALUES(?,?,?,?,?,?,?,?,?)", conflicting)
        with self.assertRaisesRegex(ContractError, "conflicts"):
            self.restore()
        self.assertCountEqual(self.observations(), [conflicting, *self.rows[4:]])
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM storage_retired_file_diagnostics").fetchone()[0], 4)

    def test_explicit_confirmation_retention_and_new_archive_are_required(self):
        with self.assertRaisesRegex(ContractError, "--confirm"):
            self.apply(confirm=False)
        with self.assertRaisesRegex(ContractError, "retention window"):
            self.apply(cutoff=time.time())
        self.archive.write_text("existing", encoding="utf-8")
        with self.assertRaisesRegex(ContractError, "existing diagnostic archive does not match"):
            self.apply()
        self.assertEqual(self.archive.read_text(encoding="utf-8"), "existing")
        self.assertEqual(self.observations(), self.rows)


if __name__ == "__main__":
    unittest.main()
