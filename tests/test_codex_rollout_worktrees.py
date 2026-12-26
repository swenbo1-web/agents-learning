"""Both fixed Codex releases must recheck the same linked checkout's permissions."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from agent_learning import install as installer
from agent_learning.codex_connect import connect
from agent_learning.git_worktrees import linked_worktree_identity


PROBE = """
import json, sys
from pathlib import Path
runtime = Path(sys.argv[1])
sys.path.insert(0, str(runtime))
from agent_learning import codex_inheritance
assert Path(codex_inheritance.__file__).resolve().parents[1] == runtime
print(json.dumps(codex_inheritance.inherited_binding(Path.cwd())))
"""


class CodexRolloutWorktreeTests(unittest.TestCase):
    def setUp(self):
        git = shutil.which("git")
        if not git:
            self.skipTest("Git is required for the linked worktree fixture")
        tmp = tempfile.TemporaryDirectory(prefix="cr-")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.primary, self.checkout = root / "primary", root / "linked checkout"
        self.primary.mkdir()
        self.home, self.codex_home = root / "home", root / "codex"
        self.config = self.home / "settings.json"
        self.store = root / "releases"
        self.old, self.new = root / "old", root / "new"
        self.env = {key: value for key, value in os.environ.items() if not key.startswith(("GIT_", "ALP_"))}
        self.env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                        GIT_AUTHOR_NAME="Fixture", GIT_AUTHOR_EMAIL="fixture@example.invalid",
                        GIT_COMMITTER_NAME="Fixture", GIT_COMMITTER_EMAIL="fixture@example.invalid",
                        ALP_HOME=str(self.home), ALP_CONFIG=str(self.config), ALP_RUNTIME_STORE=str(self.store),
                        CODEX_HOME=str(self.codex_home))
        for args in (("init", "--quiet"), ("commit", "--quiet", "--allow-empty", "-m", "fixture"),
                     ("worktree", "add", "--quiet", "--detach", str(self.checkout))):
            subprocess.run([git, *args], cwd=self.primary, env=self.env,
                           capture_output=True, check=True, timeout=15)

    def probe(self, release):
        result = subprocess.run([release["python"], "-I", "-B", "-c", PROBE, release["runtime_directory"]],
                                cwd=self.checkout, env=self.env, check=True, capture_output=True,
                                encoding="utf-8", timeout=30)
        return json.loads(result.stdout)

    def test_each_release_inherits_only_while_primary_and_worktree_allow_it(self):
        options = dict(panel_workspace=self.primary, runtime_store=self.store)
        old = installer.install(self.old, **options)
        copy_payload = installer._copy_payload

        def variant(source, package, target):
            copy_payload(source, package, target)
            if target.parent == self.store:
                # Change only the staging payload before the release manifest is created.
                with (target / "README.md").open("a", encoding="utf-8") as stream:
                    stream.write("\nSecond release.\n")

        with patch.object(installer, "_copy_payload", variant):
            new = installer.install(self.new, **options)
        self.assertEqual(old["version"], new["version"])
        self.assertNotEqual(old["release_id"], new["release_id"])
        paths = dict(home=self.home, config=self.config, codex_home=self.codex_home)
        connect(self.old, self.primary, **paths)
        project = self.primary / ".codex/config.toml"
        original = project.read_bytes()
        local = self.checkout / ".codex/config.toml"
        self.assertIsNone(self.probe(new))
        connect(self.new, self.primary, rolling_from=self.old, keep_project_launcher=True, offline_rollout=True, **paths)
        self.assertEqual(project.read_bytes(), original)
        self.assertFalse(local.exists())

        def check_both(stage, allowed):
            for release in (old, new):
                with self.subTest(stage=stage, release=release["release_id"]):
                    binding = self.probe(release)
                    if not allowed:
                        self.assertIsNone(binding)
                        continue
                    self.assertIsNotNone(binding)
                    self.assertEqual(binding["release_id"], release["release_id"])
                    self.assertEqual(binding["installation"], str(self.old))
                    if release is new:
                        self.assertEqual(binding["rollout"]["successor"], str(self.new))
                    self.assertEqual(binding["workspace"], str(self.primary))
                    self.assertEqual(binding["checkout"], str(self.checkout))

        check_both("connected", True)
        # A linked checkout's hook must use the primary's registered data paths,
        # even if the global launcher inherited different defaults.
        wrong = self.home.parent / "other-home"
        event = dict(hook_event_name="UserPromptSubmit", cwd=str(self.checkout),
                     session_id="linked-rollout", prompt="check shared connection")
        hook = Path(new["runtime_directory"]) / "hooks/dispatch.py"
        env = dict(self.env, ALP_HOME=str(wrong), ALP_CONFIG=str(wrong / "settings.json"))
        response = subprocess.run([new["python"], "-B", str(hook), "--event", "UserPromptSubmit"],
                                  input=json.dumps(event), cwd=self.checkout, env=env, capture_output=True,
                                  encoding="utf-8", timeout=30, check=True)
        self.assertIn("hookSpecificOutput", json.loads(response.stdout))
        self.assertTrue((self.home / "runtime.sqlite3").is_file())
        self.assertFalse(wrong.exists())
        disabled = original.replace(b"enabled = true", b"enabled = false")
        self.assertNotEqual(disabled, original)
        project.write_bytes(disabled)
        check_both("disabled primary", False)
        project.write_bytes(original)
        check_both("restored primary", True)

        local.parent.mkdir(exist_ok=True)
        local.write_text('[mcp_servers.agent_learning]\ndisabled_tools = ["task_update"]\n', encoding="utf-8")
        check_both("local tool restrictions", False)
        local.unlink()
        check_both("removed local override", True)

        registration = linked_worktree_identity(self.checkout)
        self.assertIsNotNone(registration)
        (registration.git_dir / "gitdir").unlink()
        check_both("revoked Git registration", False)
        self.assertEqual(project.read_bytes(), original)
