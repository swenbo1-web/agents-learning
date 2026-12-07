"""Cold-start contention has its own finite budget; it never proves readiness."""
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from agent_learning.runtime import Runtime
from agent_learning.runtime_storage import (
    STORAGE_RECEIPT_LIMIT, _signature, initialization_guard, mark_storage_ready, storage_ready,
)


class StartupGuard1451Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        # Runtime resolves its home. Windows CI may provide an 8.3 temporary
        # path, so compare the same physical directory using its canonical form.
        self.root = Path(self.temp.name).resolve()
        self.runtime = SimpleNamespace(home=self.root)

    def clock_and_lock(self, release_at):
        clock = {"now": 0.0, "attempts": 0, "releases": 0}

        @contextmanager
        def locked(path):
            self.assertEqual(path, self.root / ".runtime-initialization.lock")
            clock["attempts"] += 1
            acquired = release_at is not None and clock["now"] >= release_at
            try:
                yield acquired
            finally:
                if acquired:
                    clock["releases"] += 1

        def sleep(seconds):
            self.assertGreater(seconds, 0)
            self.assertLessEqual(seconds, .02)
            clock["now"] += seconds

        return clock, locked, sleep

    def test_default_wait_survives_a_slow_but_finite_cold_initializer(self):
        # The previous 1.5s lock allowance failed before a valid initializer
        # could finish on a busy runner. No actual sleep or machine speed is
        # involved in this regression.
        clock, locked, sleep = self.clock_and_lock(2.5)
        with patch("agent_learning.software_updates._locked", locked), \
                patch("agent_learning.runtime_storage.time.monotonic", side_effect=lambda: clock["now"]), \
                patch("agent_learning.runtime_storage.time.sleep", side_effect=sleep):
            with initialization_guard(self.runtime):
                self.assertGreaterEqual(clock["now"], 2.5)
        self.assertEqual(clock["releases"], 1)

    def test_default_wait_refuses_a_lock_that_never_releases(self):
        clock, locked, sleep = self.clock_and_lock(None)
        with patch("agent_learning.software_updates._locked", locked), \
                patch("agent_learning.runtime_storage.time.monotonic", side_effect=lambda: clock["now"]), \
                patch("agent_learning.runtime_storage.time.sleep", side_effect=sleep):
            with self.assertRaisesRegex(sqlite3.OperationalError, "initialization busy"):
                with initialization_guard(self.runtime):
                    self.fail("a busy lock cannot authorize initialization")
        # Stay below the normal Hook's 10s outer limit. A finite wait is not
        # permission to continue without the lock or to declare storage ready.
        self.assertGreater(clock["now"], 2.5)
        self.assertLess(clock["now"], 10)
        self.assertEqual(clock["releases"], 0)

    def test_runtime_still_initializes_storage_after_the_contended_wait(self):
        clock, locked, sleep = self.clock_and_lock(2.5)
        initialize = Runtime._initialize_storage
        initializers = []

        def tracked_initialize(runtime):
            initializers.append(runtime.home)
            return initialize(runtime)

        with patch("agent_learning.software_updates._locked", locked), \
                patch("agent_learning.runtime_storage.time.monotonic", side_effect=lambda: clock["now"]), \
                patch("agent_learning.runtime_storage.time.sleep", side_effect=sleep), \
                patch.object(Runtime, "_initialize_storage", tracked_initialize):
            runtime = Runtime(self.root)
        try:
            self.assertEqual(initializers, [self.root])
            self.assertEqual(runtime.db.execute("PRAGMA user_version").fetchone()[0], 27)
            self.assertEqual(runtime.db.execute("SELECT count(*) FROM runtime_storage_receipt").fetchone()[0], 1)
            self.assertEqual(clock["releases"], 1)
        finally:
            runtime.close()

    def test_explicit_short_wait_still_has_its_own_deadline(self):
        clock, locked, sleep = self.clock_and_lock(1)
        with patch("agent_learning.software_updates._locked", locked), \
                patch("agent_learning.runtime_storage.time.monotonic", side_effect=lambda: clock["now"]), \
                patch("agent_learning.runtime_storage.time.sleep", side_effect=sleep):
            with self.assertRaisesRegex(sqlite3.OperationalError, "initialization busy"):
                with initialization_guard(self.runtime, timeout=.025):
                    self.fail("an explicit smaller budget was ignored")
        self.assertAlmostEqual(clock["now"], .025)

    def test_acquired_lock_releases_after_initializer_failure(self):
        clock, locked, sleep = self.clock_and_lock(0)
        with patch("agent_learning.software_updates._locked", locked), \
                patch("agent_learning.runtime_storage.time.monotonic", side_effect=lambda: clock["now"]), \
                patch("agent_learning.runtime_storage.time.sleep", side_effect=sleep):
            with self.assertRaisesRegex(RuntimeError, "initializer failed"):
                with initialization_guard(self.runtime):
                    raise RuntimeError("initializer failed")
        self.assertEqual(clock["releases"], 1)
        self.assertEqual(clock["now"], 0)

    def test_ready_warm_open_never_waits_for_initialization_lock(self):
        home = self.root / "warm"
        first = Runtime(home)
        first.close()
        with patch("agent_learning.runtime_storage.initialization_guard",
                   side_effect=AssertionError("warm open acquired initialization lock")):
            for host in ("codex", "antigravity", "dsh"):
                runtime = Runtime(home, host=host)
                runtime.close()

    def test_ready_storage_is_shared_across_legacy_and_new_hosts_without_writes(self):
        home = self.root / "mixed-versions"
        new = Runtime(home, host="antigravity", config={})
        self.addCleanup(new.close)
        from agent_learning.knowledge_index import INDEX_VERSION
        from agent_learning.work_memory import WORK_INDEX_VERSION

        old = f"1.4.71:schema25:knowledge{INDEX_VERSION}:work{WORK_INDEX_VERSION}:startup14"
        cookie = new.db.execute("PRAGMA schema_version").fetchone()[0]

        def legacy_ready():
            # Preserve the 1.4.71 reader and its exact singleton upsert shape.
            return (new.db.execute("PRAGMA user_version").fetchone()[0] == 27
                    and tuple(new.db.execute("SELECT signature,schema_cookie FROM runtime_storage_receipt WHERE id=1")
                              .fetchone()) == (old, cookie)
                    and new.db.execute("PRAGMA schema_version").fetchone()[0] == cookie
                    and new.db.execute("SELECT version FROM knowledge_index_state WHERE id=1").fetchone()[0] == INDEX_VERSION
                    and new.db.execute("SELECT version FROM work_index_state WHERE id=1").fetchone()[0] == WORK_INDEX_VERSION)

        self.assertFalse(legacy_ready())
        new.db.execute("INSERT INTO runtime_storage_receipt VALUES(1,?,?) "
                       "ON CONFLICT(id) DO UPDATE SET signature=excluded.signature,schema_cookie=excluded.schema_cookie",
                       (old, cookie))
        self.assertTrue(storage_ready(new))
        self.assertTrue(legacy_ready())

        # A new current signature on the same schema may initialize once. It
        # must leave 1.4.71 warm and preserve the first current signature.
        other = "next-" + _signature()
        with patch("agent_learning.runtime_storage._signature", return_value=other):
            upgraded = Runtime(home, host="antigravity", config={})
            self.addCleanup(upgraded.close)
            self.assertTrue(storage_ready(upgraded))
        self.assertTrue(legacy_ready())
        self.assertTrue(storage_ready(new))

        data_version = new.db.execute("PRAGMA data_version").fetchone()[0]
        with patch("agent_learning.runtime_storage.initialization_guard",
                   side_effect=AssertionError("mixed-version warm open acquired initialization lock")):
            for _ in range(3):
                self.assertTrue(legacy_ready())
                runtime = Runtime(home, host="antigravity", config={})
                try:
                    self.assertEqual(runtime.db.total_changes, 0)
                finally:
                    runtime.close()
        self.assertEqual(new.db.execute("PRAGMA data_version").fetchone()[0], data_version)

    def test_per_signature_receipts_age_out_and_verify_storage_versions(self):
        runtime = Runtime(self.root / "bounded", config={})
        self.addCleanup(runtime.close)
        for index in range(STORAGE_RECEIPT_LIMIT + 2):
            with patch("agent_learning.runtime_storage._signature", return_value=f"release-{index}"), runtime.transaction():
                mark_storage_ready(runtime)

        cached = [row[0] for row in runtime.db.execute("SELECT signature FROM runtime_storage_ready_signatures ORDER BY rowid")]
        self.assertEqual(cached, [f"release-{index}" for index in range(2, STORAGE_RECEIPT_LIMIT + 2)])
        with patch("agent_learning.runtime_storage._signature", return_value=cached[-1]):
            self.assertTrue(storage_ready(runtime))
            for table in ("knowledge_index_state", "work_index_state"):
                runtime.db.execute(f"UPDATE {table} SET version=version+1 WHERE id=1")
                self.assertFalse(storage_ready(runtime), table)
                runtime.db.execute(f"UPDATE {table} SET version=version-1 WHERE id=1")
                self.assertTrue(storage_ready(runtime), table)
            runtime.db.execute("CREATE TABLE simulated_external_schema_change(id INTEGER)")
            self.assertFalse(storage_ready(runtime))
            cookie = runtime.db.execute("PRAGMA schema_version").fetchone()[0]
            runtime.db.execute("UPDATE runtime_storage_receipt SET schema_cookie=? WHERE id=1", (cookie,))
            self.assertFalse(storage_ready(runtime), "the legacy writer cannot bless a stale per-signature row")

    def test_disposable_receipts_are_rebuilt_without_changing_events(self):
        runtime = Runtime(self.root / "invalid-cache", config={})
        self.addCleanup(runtime.close)
        project = runtime.project(self.root)
        event = runtime.record_event(project, "chat", "UserPromptSubmit", {"prompt": "Sandbox evidence"})
        for malformed in (None, "(signature TEXT)",
                          "(signature TEXT PRIMARY KEY NOT NULL,schema_cookie INTEGER NOT NULL) WITHOUT ROWID"):
            with self.subTest(malformed=malformed):
                runtime.db.execute("DROP TABLE runtime_storage_ready_signatures")
                runtime.db.execute("DELETE FROM runtime_storage_receipt")
                if malformed:
                    runtime.db.execute("CREATE TABLE runtime_storage_ready_signatures" + malformed)

                reopened = Runtime(runtime.home, config={})
                try:
                    self.assertTrue(storage_ready(reopened))
                    receipt = reopened.db.execute("SELECT rowid,signature FROM runtime_storage_ready_signatures").fetchone()
                    self.assertEqual(tuple(receipt), (1, _signature()))
                    observed = reopened.db.execute("SELECT * FROM events WHERE id=?", (event["id"],)).fetchone()
                    self.assertEqual(dict(observed), event)
                finally:
                    reopened.close()


if __name__ == "__main__":
    unittest.main()
