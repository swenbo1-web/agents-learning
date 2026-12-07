"""Retry temporary review cleanup without revisiting active or unrelated files."""
from contextlib import ExitStack
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from agent_learning.admin import admin_once
from agent_learning.admin_review_directory import ReviewDirectory
from agent_learning.runtime import Runtime


class ReviewDirectoryTests(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory(prefix="alp-review-directory-")
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name)
        self.home = self.root / "home"
        self.temp = self.root / "tmp"
        self.home.mkdir()
        self.temp.mkdir()
        temp_root = patch("agent_learning.admin_review_directory.tempfile.gettempdir", return_value=str(self.temp))
        temp_root.start()
        self.addCleanup(temp_root.stop)

    def test_retries_only_marked_own_directories_in_batches(self):
        retired = [ReviewDirectory(self.home) for _ in range(11)]
        active = ReviewDirectory(self.home)
        other_home = self.root / "other-home"
        other_home.mkdir()
        foreign = ReviewDirectory(other_home)
        unrelated = active.root / "notes"
        unrelated.mkdir()
        (unrelated / "user.txt").write_text("keep", encoding="utf-8")

        with patch("agent_learning.admin_review_directory.shutil.rmtree", side_effect=PermissionError("busy")):
            for review in [*retired, foreign]:
                (review.path / "events.log").write_text("fixture", encoding="utf-8")
                review.cleanup()
        (active.pending / unrelated.name).touch()

        first_retry = ReviewDirectory(self.home)
        self.assertEqual(sum(review.path.is_dir() for review in retired), 3)
        second_retry = ReviewDirectory(self.home)
        self.assertFalse(any(review.path.exists() for review in retired))
        self.assertTrue(active.path.is_dir())
        self.assertTrue(foreign.path.is_dir())
        self.assertEqual((unrelated / "user.txt").read_text(encoding="utf-8"), "keep")
        self.assertEqual([path.name for path in active.pending.iterdir()], ["notes"])
        first_retry.cleanup()
        second_retry.cleanup()
        self.assertFalse(first_retry.path.exists())
        self.assertFalse(second_retry.path.exists())

    def test_file_where_pending_queue_belongs_does_not_fail_a_new_review(self):
        first = ReviewDirectory(self.home)
        first.pending.write_text("unrelated file", encoding="utf-8")
        with patch("agent_learning.admin_review_directory.shutil.rmtree", side_effect=PermissionError("busy")):
            first.cleanup()
        later = ReviewDirectory(self.home)
        later.cleanup()
        self.assertFalse(later.path.exists())
        self.assertEqual(first.pending.read_text(encoding="utf-8"), "unrelated file")

    @unittest.skipUnless(os.name == "nt", "requires Windows sharing semantics")
    def test_busy_windows_log_preserves_receipt_and_cleans_after_release(self):
        workspace = self.root / "project"
        workspace.mkdir()
        script = self.root / "reviewer.py"
        script.write_text(
            "import json, sys\n"
            "from pathlib import Path\n"
            "sys.stdin.buffer.read()\n"
            "output = Path(sys.argv[sys.argv.index('--output-last-message') + 1])\n"
            "output.write_text(json.dumps({'decision': 'skip', 'reason': 'Fixture', 'candidate': None}), encoding='utf-8')\n",
            encoding="utf-8",
        )
        runtime = Runtime(self.home, config={"admin": {"enabled": True, "command": [sys.executable, "-B", str(script)]}})
        self.addCleanup(runtime.close)
        project = runtime.project(workspace)
        first = runtime.feedback(project, "chat", "First report")
        next_case = runtime.feedback(project, "chat", "Another independent report")
        spawn = subprocess.Popen
        retired = []

        with ExitStack() as handles:
            def launch(*args, **kwargs):
                directory = Path(kwargs["cwd"])
                if not retired:
                    handles.enter_context((directory / "events.log").open("rb"))
                    retired.append(directory)
                return spawn(*args, **kwargs)

            handles.enter_context(patch("agent_learning.admin_providers.executor_capability", return_value={"ready": True}))
            handles.enter_context(patch("agent_learning.admin.subprocess.Popen", side_effect=launch))
            result = admin_once(runtime, project, first["id"])
            self.assertEqual(result["status"], "skip")
            self.assertTrue((retired[0] / "events.log").exists())
            self.assertTrue((retired[0].parent / "pending" / retired[0].name).is_file())

        with patch("agent_learning.admin_providers.executor_capability", return_value={"ready": True}):
            later = admin_once(runtime, project, next_case["id"])
        self.assertEqual(later["status"], "skip")
        self.assertFalse(retired[0].exists())
        self.assertFalse((retired[0].parent / "pending" / retired[0].name).exists())
        self.assertEqual(runtime.db.execute("SELECT COUNT(*) FROM review_receipts").fetchone()[0], 2)
