import sqlite3
from types import SimpleNamespace
import unittest

from agent_learning.storage_cleanup_preview import cleanup_batch, cleanup_plan_id, preview_cleanup
from agent_learning.work_file_diagnostics import install as install_file_diagnostics
from agent_learning.work_recovery import install as install_work_recovery


class StorageCleanupPreviewTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        runtime = SimpleNamespace(db=self.db)
        install_file_diagnostics(runtime)
        install_work_recovery(runtime)

    def observe(self, event_id, created, *, project="project", host="codex", conversation="chat",
                reasons='{"outside_workspace":1}'):
        self.db.execute("INSERT INTO work_file_observations VALUES(?,?,?,?,?,?,?,?,?)",
                        (project, host, conversation, str(event_id), created, 1, 0, 1, reasons))

    def plan(self, cutoff, project="project"):
        self.db.commit()
        changes = self.db.total_changes
        self.db.execute("PRAGMA query_only=ON")
        result = preview_cleanup(self.db, project, cutoff)
        self.assertEqual(self.db.total_changes, changes)
        return result["work_file_observations"]

    def test_retains_window_in_every_host_and_conversation(self):
        for i in range(110):
            self.observe(i, i)
        self.observe("other-host", -8, host="antigravity")
        self.observe("other-conversation", -7, conversation="new-chat")
        self.observe("dsh-chat", -6, host="dsh", conversation="new-chat")
        self.observe("foreign", -5, project="foreign")

        result = self.plan(120)

        self.assertEqual(result["rows_total"], 113)
        self.assertEqual(result["protected_recent_rows_per_view"], 101)
        self.assertEqual(result["rows_eligible"], 9)
        self.assertEqual(result["reason_text_bytes_eligible"], 9 * len('{"outside_workspace":1}'))
        self.assertTrue(result["requires_replay_verification"])

    def test_retains_ties_and_rows_at_the_cutoff(self):
        for i in range(100):
            self.observe(i, 100 + i, reasons="{}")
        self.observe("boundary-a", 90)
        self.observe("boundary-b", 90)
        self.observe("equal-cutoff", 89)
        self.observe("strictly-older", 88, reasons="{}")

        self.assertEqual(self.plan(91)["rows_eligible"], 2)
        result = self.plan(89)

        self.assertEqual(result["rows_total"], 104)
        self.assertEqual(result["rows_eligible"], 1)
        self.assertEqual(result["reason_text_bytes_eligible"], 2)

    def test_pending_repair_protects_matching_event_only_in_its_project(self):
        for i in range(104):
            self.observe(i, i, reasons="{}")
        self.db.executemany("INSERT INTO work_capture_pending "
                            "(project,event_id,checkout_key,workspace,capture_digest,capture,created) "
                            "VALUES(?,?,?,?,?,?,?)", (
            ("project", "0", "checkout", "workspace", "digest", "{}", 0),
            ("foreign", "1", "checkout", "workspace", "digest", "{}", 1),
        ))

        result = self.plan(104)

        self.assertEqual(result["rows_eligible"], 2)

    def test_empty_project_and_all_recent_are_successful_zero_estimates(self):
        for i in range(103):
            self.observe(i, 200 + i)

        self.assertEqual(self.plan(200)["rows_eligible"], 0)
        self.assertEqual(self.plan(1000, "another-project")["rows_total"], 0)

    def test_large_mixed_owners_preserve_the_exact_retention_plan_and_batch_order(self):
        protected = set()
        for host in ("dsh", "codex", "antigravity"):
            for chat, count in (("short", 50), ("exact", 101), ("long", 613), ("ties", 344)):
                for i in range(count):
                    event_id = f"{host}-{chat}-{i:03}"
                    stamp = 7 if chat == "ties" else i // 6
                    self.observe(event_id, stamp, host=host, conversation=chat, reasons='{"示例":1}')
                    if i % 31 == 0:
                        protected.add(event_id)
        self.db.executemany("INSERT INTO work_capture_pending "
                            "(project,event_id,checkout_key,workspace,capture_digest,capture,created) "
                            "VALUES('project',?,'c','w','d','{}',0)", ((key,) for key in protected))
        self.observe("sibling", -1, project="foreign")
        for cutoff in (3, 86, 200):
            # Reference the prior rank contract independently of the indexed implementation.
            rows = self.db.execute("SELECT *, RANK() OVER (PARTITION BY host,conversation ORDER BY created DESC) "
                                   "FROM work_file_observations WHERE project='project' "
                                   "ORDER BY created,host,conversation,event_id")
            expected = [row[:-1] for row in rows if row[-1] > 101 and row[4] < cutoff and row[3] not in protected]
            result = self.plan(cutoff)
            self.assertEqual(result["rows_eligible"], len(expected))
            self.assertEqual(result["reason_text_bytes_eligible"], len(expected) * len('{"示例":1}'.encode()))
            self.assertEqual(cleanup_batch(self.db, "project", cutoff), expected[:1000])
            self.assertEqual(result["plan_id"], cleanup_plan_id("project", cutoff, expected[:1000]))
            self.assertEqual(result["remaining_rows"], len(expected[1000:]))

    def test_many_small_owners_only_read_the_index_to_find_retention_edges(self):
        for i in range(12000):
            self.observe(i, i, conversation=f"group-{i % 300}")
        steps = []
        self.db.set_progress_handler(lambda: steps.append(None) or 0, 1000)
        try:
            result = self.plan(18000)
        finally:
            self.db.set_progress_handler(None, 0)
        self.assertEqual(result["rows_eligible"], 0)
        self.assertLess(len(steps), 500)

    def test_interruption_remains_visible_to_the_report_budget_handler(self):
        self.db.set_progress_handler(lambda: 1, 1)
        with self.assertRaisesRegex(sqlite3.OperationalError, "interrupted"):
            preview_cleanup(self.db, "project", 100)


if __name__ == "__main__":
    unittest.main()
