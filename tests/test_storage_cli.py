"""Exercise the public storage commands on an isolated SQLite database."""
from contextlib import closing, redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from agent_learning.cli import main
from agent_learning.runtime import Runtime


class StorageCliTests(unittest.TestCase):
    def setUp(self):
        area = Path(__file__).resolve().parents[1] / "build" / "local"
        area.mkdir(parents=True, exist_ok=True)
        directory = TemporaryDirectory(prefix="storage-cli-", dir=area)
        self.addCleanup(directory.cleanup)
        root = Path(directory.name).resolve()
        self.home = root / "home"
        self.workspace = root / "project-a"
        self.other = root / "project-b"
        self.workspace.mkdir()
        self.other.mkdir()
        config = root / "config.json"
        config.write_text("{}", encoding="utf-8")
        isolated = patch.dict(os.environ, {"ALP_CONFIG": str(config), "ALP_HOME": str(self.home)})
        isolated.start()
        self.addCleanup(isolated.stop)

    def cli(self, command, *args, workspace=None):
        output, error = StringIO(), StringIO()
        options = ["--workspace", str(workspace)] if workspace is not None else []
        with patch.object(Runtime, "__init__", side_effect=AssertionError("storage initialized Runtime")), \
                redirect_stdout(output), redirect_stderr(error):
            code = main([*options, command, *args])
        return code, json.loads(output.getvalue() or error.getvalue())

    def test_both_commands_require_an_explicit_absolute_workspace(self):
        for command in ("storage-status", "storage-cleanup-plan"):
            for workspace in (None, Path("relative")):
                with self.subTest(command=command, workspace=workspace):
                    code, report = self.cli(command, workspace=workspace)
                    self.assertEqual(code, 1)
                    self.assertIn("--workspace", report["reason"])
        self.assertFalse(self.home.exists())

    def test_unregistered_workspace_is_not_added_to_an_existing_database(self):
        with closing(Runtime(self.home, config={})) as runtime:
            runtime.project(self.workspace)
        database = self.home / "runtime.sqlite3"
        before = database.read_bytes()

        code, report = self.cli("storage-cleanup-plan", workspace=self.other)

        self.assertEqual(code, 1)
        self.assertEqual(report["status"], "error")
        self.assertEqual(database.read_bytes(), before)

    def test_both_commands_resolve_only_the_selected_project(self):
        with closing(Runtime(self.home, config={})) as runtime:
            first = runtime.project(self.workspace)
            second = runtime.project(self.other)
        self.assertNotEqual(first, second)
        database = self.home / "runtime.sqlite3"
        before = database.read_bytes()

        for command, options in (("storage-status", ("--days", "14", "--tool-sample", "0")),
                                 ("storage-cleanup-plan", ("--retain-days", "45"))):
            with self.subTest(command=command):
                code, report = self.cli(command, *options, workspace=self.workspace)
                self.assertEqual(code, 0, report)
                self.assertEqual(report["project_id"], first)
                self.assertNotIn(second, json.dumps(report))
        self.assertEqual(database.read_bytes(), before)

    def test_invalid_bounds_create_no_data_directory(self):
        for command, option, value in (("storage-status", "--days", "0"),
                                       ("storage-status", "--days", "91"),
                                       ("storage-status", "--tool-sample", "2001"),
                                       ("storage-cleanup-plan", "--retain-days", "3651")):
            with self.subTest(option=option, value=value):
                code, report = self.cli(command, option, value, workspace=self.workspace)
                self.assertEqual(code, 1)
                self.assertIn(option, report["reason"])
        self.assertFalse(self.home.exists())

    def test_invalid_cloud_target_has_no_network_or_output_side_effects(self):
        source = self.home.parent / "source.gz"
        source.write_bytes(b"archive verification must also wait for URL preflight")
        sealed = self.home.parent / "sealed.age"
        synthetic = "fixture-signed-query"
        with (patch.dict(os.environ, {"ALP_STORAGE_UPLOAD_URL": f"http://objects.example/x?token={synthetic}"}),
              patch("agent_learning.storage_cloud.seal_archive") as seal,
              patch("agent_learning.storage_cloud.http.client.HTTPSConnection") as network):
            code, result = self.cli("storage-project-upload", str(source), str(sealed),
                                    "--recipient", "fixture", "--confirm")
        self.assertEqual(code, 1)
        self.assertIn("signed HTTPS URL", result["reason"])
        self.assertNotIn(synthetic, result["reason"])
        self.assertFalse(sealed.exists())
        self.assertFalse(self.home.exists())
        seal.assert_not_called()
        network.assert_not_called()

    def test_cleanup_replays_the_exact_cli_preview_and_restores(self):
        with closing(Runtime(self.home, config={})) as runtime:
            project = runtime.project(self.workspace)
            cutoff = time.time() - 31 * 86400
            runtime.db.executemany("INSERT INTO work_file_observations VALUES(?,?,?,?,?,?,?,?,?)", [
                (project, "codex", "fixture", f"event-{index}", cutoff + index, 1, 0, 1, "{}")
                for index in range(103)
            ])
        code, plan = self.cli("storage-cleanup-plan", "--retain-days", "30", workspace=self.workspace)
        self.assertEqual(code, 0, plan)
        diagnostics = plan["diagnostics"]["work_file_observations"]
        self.assertEqual(diagnostics["batch_rows"], 2)
        archive = self.home.parent / "diagnostics.gz"
        flags = (str(archive), "--retain-days", str(plan["retain_days"]), "--cutoff", str(plan["cutoff"]),
                 "--plan-id", diagnostics["plan_id"])
        code, result = self.cli("storage-cleanup-apply", *flags, workspace=self.workspace)
        self.assertEqual(code, 1, result)
        self.assertFalse(archive.exists())

        code, result = self.cli("storage-cleanup-apply", *flags, "--confirm", workspace=self.workspace)
        self.assertEqual((code, result["status"], result["rows"]), (0, "cleaned", 2))
        code, result = self.cli("storage-cleanup-restore", str(archive), "--confirm", workspace=self.workspace)
        self.assertEqual((code, result["status"], result["rows"]), (0, "restored", 2))

    def test_archives_use_the_public_cli_without_initializing_runtime(self):
        with closing(Runtime(self.home, config={})) as runtime:
            project = runtime.project(self.workspace)
            runtime.project(self.other)

        def run(command, *args, workspace=None, status):
            code, result = self.cli(command, *(str(arg) for arg in args), workspace=workspace)
            self.assertEqual((code, result["status"]), (0, status), result)
            return result

        area = self.home.parent
        evidence, snapshot = area / "evidence.gz", area / "shared.gz"
        exported = run("storage-project-export", evidence, workspace=self.workspace, status="exported")
        verified = run("storage-project-verify", evidence, status="verified")
        restored = run("storage-project-restore", evidence, area / "evidence.sqlite3", status="restored")
        self.assertEqual(exported["project_id"], project)
        self.assertEqual(exported["sha256"], verified["sha256"])
        self.assertEqual(exported["sha256"], restored["sha256"])

        backed_up = run("backup", snapshot, "--compressed", status="backed_up")
        unpacked = run("storage-backup-unpack", snapshot, area / "shared.sqlite3", "--sha256",
                       backed_up["sha256"].upper(), status="restored")
        self.assertEqual(backed_up["sha256"], unpacked["sha256"])


if __name__ == "__main__":
    unittest.main()
