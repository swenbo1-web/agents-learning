"""A complete stage source page needs no second scan to report omissions."""
from pathlib import Path
import tempfile
import unittest

from agent_learning.phase_review import configure, seal_phase
from agent_learning.runtime import Runtime


class PhaseSourceCountTests(unittest.TestCase):
    def test_source_scan_and_exact_omissions_at_page_boundary(self):
        with tempfile.TemporaryDirectory(prefix="phase-count-") as directory:
            root = Path(directory)
            workspace = root / "project"
            workspace.mkdir()
            runtime = Runtime(root / "home", config={})
            try:
                project = runtime.project(workspace)
                configure(runtime, project, {"mode": "phase"}, 0)
                for size in (1, 1999, 2000, 2003):
                    with self.subTest(size=size):
                        self.check_page(runtime, project, size)
            finally:
                runtime.close()

    def check_page(self, runtime, project, size):
        conversation = runtime.host_conversation(f"page-{size}")
        task = runtime.task_update(project, conversation, "Check source coverage", new_task=True)
        binding = {"task_id": task["id"], "task_revision": task["revision"], "outcome": "reported"}
        with runtime.transaction():
            for index in range(size - 1):
                runtime._event(project, conversation, "UserPromptSubmit", {"prompt": str(index)}, **binding)
        runtime.task_update(project, conversation, task["goal"], status="delivered")
        phase = runtime.db.execute("SELECT * FROM review_phases WHERE task_id=?", (task["id"],)).fetchone()
        counts = []
        with runtime.transaction():
            stop, _ = runtime._event(project, conversation, "Stop", {"last_assistant_message": "done"}, **binding)
            runtime.db.set_trace_callback(lambda sql: counts.append(sql) if sql.startswith(
                "SELECT COUNT(*) FROM events e LEFT JOIN work_memories m ") else None)
            try:
                self.assertTrue(seal_phase(runtime, project, phase, stop["id"]))
            finally:
                runtime.db.set_trace_callback(None)
        result = runtime.db.execute("SELECT state,event_id,omitted_sources FROM review_phases WHERE id=?",
                                    (phase["id"],)).fetchone()
        self.assertEqual(tuple(result), ("sealed", stop["id"], max(0, size - 2000)))
        retained = runtime.db.execute("SELECT COUNT(*) FROM problem_events pe JOIN problems p ON p.id=pe.problem "
                                      "WHERE p.project=? AND p.conversation=?", (project, conversation)).fetchone()[0]
        self.assertEqual(retained, min(size, 2000))
        self.assertEqual(len(counts), int(size >= 2000))
