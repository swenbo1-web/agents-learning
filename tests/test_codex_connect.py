"""Codex catalog/project wiring, with isolated installations and no host/model."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from agent_learning.cli import main, parser
from agent_learning.codex_connect import ENV, PLUGIN, SERVER, _document, _patch, connect
from agent_learning.codex_actions import _write_atomic
from agent_learning.git_worktrees import linked_worktree_identity
from agent_learning.install import install
from agent_learning.runtime import ContractError


class CodexConnectionDocumentTests(unittest.TestCase):
    def test_multiline_strings_comments_and_unrelated_tables_are_preserved(self):
        text = '# keep\ninstructions = """Example:\n[mcp_servers.agent_learning]\ncommand = "fake"\n"""\n\n'
        text += '[other]\nvalues = [\n "a#b",\n "[mcp_servers.agent_learning]",\n]\n'
        text += '[[other.records]]\nname = "record"\n'
        result = _patch(text, {SERVER: {"command": "python", "args": ["serve"]}}, {})
        self.assertTrue(result.startswith(text))
        self.assertIn('command = "python"', result)
        self.assertEqual(len([p for p in _document(result)[1] if p == (*SERVER, "command")]), 1)

    def test_dotted_and_quoted_keys_are_edited_without_duplicate_tables(self):
        text = '[ "mcp_servers" . agent_learning ] # old header\nstartup_timeout_sec = 40\n'
        result = _patch(text, {SERVER: {"command": "python", "args": ["serve"]}}, {})
        self.assertIn('startup_timeout_sec = 40', result)
        self.assertEqual(result.count('old header'), 1)
        self.assertEqual(_document(result)[1][(*SERVER, "command")][2], '"python"')

    def test_inline_configuration_is_preserved_for_manual_resolution(self):
        for text in ('mcp_servers = {agent_learning = {command="custom"}}\n',
                     '[mcp_servers]\nagent_learning = {command="custom"}\n'):
            with self.assertRaisesRegex(ContractError, "manual wiring"):
                _patch(text, {SERVER: {"command": "python"}}, {})

    def test_incomplete_strings_arrays_or_duplicate_fields_are_rejected(self):
        for text in ('[]\n', 'note = """unfinished', 'value = [1,2', '[other]\nx=1\nx=2\n',
                     '[mcp_servers.agent_learning]\n[mcp_servers.agent_learning]\n'):
            with self.assertRaises(ContractError):
                _patch(text, {SERVER: {"command": "python"}}, {})

    def test_array_of_tables_repeat_keys_across_elements(self):
        # 数组表的每个元素是独立表，同名键不是重复字段；否则合法配置会被拒。
        text = '[[profiles]]\nname = "a"\n\n[[profiles]]\nname = "b"\n'
        result = _patch(text, {SERVER: {"command": "python", "args": ["serve"]}}, {})
        self.assertTrue(result.startswith(text))
        self.assertEqual(result.count('[[profiles]]'), 2)
        self.assertEqual([entry[2] for path, entry in _document(result)[1].items()
                          if path[0] == "profiles" and path[-1] == "name"], ['"a"', '"b"'])
        # 同一元素内的真实重复仍必须拒绝。
        with self.assertRaises(ContractError):
            _patch('[[profiles]]\nname = "a"\nname = "b"\n', {SERVER: {"command": "python"}}, {})

    def test_array_subtables_and_nested_arrays_keep_their_parent_instance(self):
        text = ('[[profiles]]\nname="a"\n[profiles.env]\nFOO="a"\n'
                '[[profiles.actions]]\nname="run"\n[profiles.actions.env]\nFOO="run"\n'
                '[[profiles.actions]]\nname="test"\n[profiles.actions.env]\nFOO="test"\n'
                '[[profiles]]\nname="b"\n[profiles.env]\nFOO="b"\n'
                '[[profiles.actions]]\nname="build"\n[profiles.actions.env]\nFOO="build"\n')
        result = _patch(text, {SERVER: {"command": "python", "args": ["serve"]}}, {})
        self.assertTrue(result.startswith(text))
        fields = _document(result)[1]
        self.assertEqual(len([path for path in fields if path[-1] == "FOO"]), 5)
        for duplicate in ('[[profiles]]\n[profiles.env]\nx=1\nx=2\n',
                          '[[profiles]]\n[profiles.env]\nx=1\n[profiles.env]\ny=2\n',
                          '[[mcp_servers]]\nname="foreign"\n', '[broken]]\nx=1\n'):
            with self.subTest(configuration=duplicate), self.assertRaises(ContractError):
                _patch(duplicate, {SERVER: {"command": "python"}}, {})


class CodexConnectTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="cc-")
        self.root = Path(self.temp.name).resolve()
        self.addCleanup(self.cleanup)
        self.workspace, self.target = self.root / "项目 workspace", self.root / "export"
        self.workspace.mkdir()
        self.home, self.codex_home = self.root / "knowledge", self.root / "codex"
        self.config = self.home / "settings.json"
        self.exported = install(self.target, runtime_store=self.root / "releases", panel_workspace=self.workspace)
        self.global_path, self.project_path = self.codex_home / "config.toml", self.workspace / ".codex/config.toml"

    def cleanup(self):
        from agent_learning.release import filesystem_path
        if self.root.exists():
            shutil.rmtree(filesystem_path(self.root), ignore_errors=True)
        self.temp.cleanup()

    def connect(self, **options):
        return connect(self.target, self.workspace, home=self.home, config=self.config,
                       codex_home=self.codex_home, **options)

    def seed(self, path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value, encoding="utf-8")

    def fields(self, path):
        return _document(path.read_text(encoding="utf-8"))[1]

    def test_check_does_not_create_host_config_project_config_or_knowledge(self):
        state = self.connect(check=True)
        self.assertEqual(state["status"], "needs_connection")
        self.assertEqual(len(state["changes_needed"]), 2)
        for path in (self.codex_home, self.home, self.project_path):
            self.assertFalse(path.exists())

    def test_connect_is_idempotent_and_separates_catalog_from_project_binding(self):
        state = self.connect()
        self.assertFalse(state["administrator_started"])
        self.assertEqual(state["changes_needed"], [])
        self.assertEqual((state["menu_scope"], state["controls_scope"]), ("host", "installed_project"))
        global_fields, project_fields = self.fields(self.global_path), self.fields(self.project_path)
        self.assertIn("--panel-discovery", json.loads(global_fields[(*SERVER, "args")][2]))
        self.assertNotIn("--panel-installation", global_fields[(*SERVER, "args")][2])
        self.assertIn("--panel-installation", json.loads(project_fields[(*SERVER, "args")][2]))
        self.assertEqual(json.loads(project_fields[(*SERVER, "cwd")][2]), str(self.workspace))
        for fields in (global_fields, project_fields):
            self.assertEqual(json.loads(fields[(*ENV, "ALP_HOME")][2]), str(self.home))
            self.assertEqual(json.loads(fields[(*ENV, "ALP_CONFIG")][2]), str(self.config))
            self.assertEqual(fields[(*PLUGIN, "enabled")][2], "false")
        again = self.connect()
        self.assertFalse(again["restart_required"])
        self.assertNotIn("backup_directory", again)
        self.assertEqual(self.connect(check=True)["status"], "connected")
        self.assertFalse(self.home.exists())

    def test_existing_configuration_comments_and_private_fields_stay_in_place(self):
        old = '# keep model settings\nmodel = "configured-model"\n\n[other]\nnote = "private-fixture"\n'
        self.seed(self.global_path, old)
        state = self.connect()
        self.assertTrue(self.global_path.read_text(encoding="utf-8").startswith(old))
        backup = Path(state["backup_directory"])
        saved = [p.read_text(encoding="utf-8") for p in backup.glob("*.toml")]
        self.assertIn(old, saved)
        self.assertNotIn("private-fixture", json.dumps(state))

    def test_foreign_mcp_connection_is_not_overwritten_in_either_config(self):
        old = '[mcp_servers.agent_learning]\ncommand = "another-program"\nargs = ["serve"]\n'
        self.seed(self.project_path, old)
        with self.assertRaisesRegex(ContractError, "could not be verified"):
            self.connect()
        self.assertEqual(self.project_path.read_text(encoding="utf-8"), old)
        self.assertFalse(self.global_path.exists())

    def test_known_runtime_can_upgrade_while_preserving_unrelated_server_fields(self):
        self.connect()
        old = self.project_path.read_text(encoding="utf-8")
        old = old.replace('[mcp_servers.agent_learning]\n', '[mcp_servers.agent_learning]\nstartup_timeout_sec = 45\n')
        self.project_path.write_text(old, encoding="utf-8")
        self.connect()
        self.assertIn('startup_timeout_sec = 45', self.project_path.read_text(encoding="utf-8"))

    def test_previous_documented_literal_and_multiline_argv_can_be_upgraded(self):
        self.connect()
        old = self.project_path.read_text(encoding="utf-8")
        args = json.loads(self.fields(self.project_path)[(*SERVER, "args")][2])
        replacement = '[\n' + ''.join("  '" + item + "', # argv\n" for item in args) + ']'
        old = old.replace(json.dumps(args, ensure_ascii=False), replacement)
        self.project_path.write_text(old, encoding="utf-8")
        self.connect()
        self.assertEqual(json.loads(self.fields(self.project_path)[(*SERVER, "args")][2]), args)

    def test_second_write_failure_rolls_back_the_first_and_keeps_original_backup(self):
        old = '# original global\n'
        self.seed(self.global_path, old)
        failed = False
        def write(path, raw):
            nonlocal failed
            if path == self.project_path and not failed:
                failed = True
                raise OSError("isolated write failure")
            return _write_atomic(path, raw)
        with patch("agent_learning.codex_connect._write_atomic", side_effect=write):
            with self.assertRaisesRegex(OSError, "isolated write failure"):
                self.connect()
        self.assertEqual(self.global_path.read_text(encoding="utf-8"), old)
        self.assertFalse(self.project_path.exists())

    def test_concurrent_project_edit_is_preserved_and_own_global_write_is_rolled_back(self):
        old, changed = '# original\n', '# external edit\n'
        self.seed(self.global_path, old)
        def write(path, raw):
            result = _write_atomic(path, raw)
            if path == self.global_path and raw.decode("utf-8") != old:
                self.seed(self.project_path, changed)
            return result
        with patch("agent_learning.codex_connect._write_atomic", side_effect=write):
            with self.assertRaisesRegex(ContractError, "changed during"):
                self.connect()
        self.assertEqual(self.global_path.read_text(encoding="utf-8"), old)
        self.assertEqual(self.project_path.read_text(encoding="utf-8"), changed)

    def test_other_workspace_cannot_reuse_an_installed_projects_binding(self):
        other = self.root / "other"
        other.mkdir()
        with self.assertRaisesRegex(ContractError, "exactly match"):
            connect(self.target, other, codex_home=self.codex_home)

    def git_fixture(self):
        git = shutil.which("git")
        if not git:
            self.skipTest("Git is required for the linked worktree fixture")
        environment = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        environment.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                           GIT_AUTHOR_NAME="Fixture", GIT_AUTHOR_EMAIL="fixture@example.invalid",
                           GIT_COMMITTER_NAME="Fixture", GIT_COMMITTER_EMAIL="fixture@example.invalid")

        def run_git(*args):
            subprocess.run([git, *args], cwd=self.workspace, env=environment, check=True,
                           capture_output=True, timeout=15)

        run_git("init", "--quiet")
        run_git("commit", "--quiet", "--allow-empty", "-m", "fixture")

        def add(name):
            checkout = self.root / name
            run_git("worktree", "add", "--quiet", "--detach", str(checkout))
            return checkout
        return add

    def test_linked_worktree_uses_primary_installation_without_a_separate_connector(self):
        worktree = self.git_fixture()("linked checkout")
        worktree_path = worktree / ".codex/config.toml"
        options = {"home": self.home, "config": self.config, "codex_home": self.codex_home}
        with self.assertRaisesRegex(ContractError, "connect the installed primary project"):
            connect(self.target, worktree, **options)
        self.assertFalse(worktree_path.exists())
        self.assertFalse(self.global_path.exists())

        self.connect()
        original_project = self.project_path.read_bytes()
        original_global = self.global_path.read_bytes()

        with self.assertRaisesRegex(ContractError, "primary connector's ALP_HOME"):
            connect(self.target, worktree, home=self.root / "wrong home", codex_home=self.codex_home)
        with patch.dict(os.environ, {"ALP_HOME": str(self.root / "wrong home"),
                                     "ALP_CONFIG": str(self.root / "wrong config.json")}):
            checked = connect(self.target, worktree, check=True, codex_home=self.codex_home)
            self.assertEqual(checked["changes_needed"], [])
            self.assertFalse(worktree_path.exists())
            connected = connect(self.target, worktree, codex_home=self.codex_home)
        self.assertEqual(connected["workspace"], str(self.workspace))
        self.assertTrue(connected["worktree_inheritance"])
        self.assertEqual(connected["changed_configs"], [])
        self.assertFalse(worktree_path.parent.exists())
        self.assertIn("--inherit-worktrees", self.fields(self.global_path)[(*SERVER, "args")][2])
        self.assertEqual(self.project_path.read_bytes(), original_project)
        self.assertEqual(self.global_path.read_bytes(), original_global)
        self.assertFalse(connect(self.target, worktree, **options)["restart_required"])
        self.assertFalse(self.home.exists())

        spoof = self.root / "spoofed checkout"
        spoof.mkdir()
        shutil.copyfile(worktree / ".git", spoof / ".git")
        with self.assertRaisesRegex(ContractError, "exactly match"):
            connect(self.target, spoof, **options)
        self.assertFalse((spoof / ".codex/config.toml").exists())
        self.assertEqual(self.global_path.read_bytes(), original_global)

    def test_batch_checks_existing_and_new_checkouts_and_preserves_primary_data_paths(self):
        add = self.git_fixture()
        first = add("first checkout")
        paths = [root / ".codex/config.toml" for root in (self.workspace, first)]
        checked = self.connect(all_worktrees=True, check=True)
        self.assertEqual(set(checked["changes_needed"]), {str(self.global_path), *map(str, paths)})
        self.assertFalse(any(path.parent.exists() for path in (*paths, self.global_path)))
        self.connect(all_worktrees=True)
        originals = {path: path.read_bytes() for path in (*paths, self.global_path)}
        second = add("second 新工作树")
        missing = second / ".codex/config.toml"
        with patch.dict(os.environ, {"ALP_HOME": str(self.root / "wrong home"),
                                     "ALP_CONFIG": str(self.root / "wrong config.json")}):
            checked = connect(self.target, self.workspace, codex_home=self.codex_home, check=True, all_worktrees=True)
        self.assertEqual(checked["status"], "needs_connection")
        self.assertEqual(checked["changes_needed"], [str(missing)])
        self.assertEqual({row["workspace"]: row["status"] for row in checked["worktrees"]}, {
            str(self.workspace): "connected", str(first): "connected", str(second): "needs_connection"})
        self.assertFalse(missing.parent.exists())
        result = subprocess.run(checked["connect_argv"], cwd=second, check=True, capture_output=True, timeout=30)
        self.assertEqual(json.loads(result.stdout)["changed_configs"], [str(missing)])
        fields = self.fields(missing)
        self.assertEqual(json.loads(fields[(*SERVER, "cwd")][2]), str(second))
        self.assertEqual(fields[(*SERVER, "args")][2], self.fields(self.project_path)[(*SERVER, "args")][2])
        self.assertEqual(json.loads(fields[(*ENV, "ALP_HOME")][2]), str(self.home))
        self.assertEqual(json.loads(fields[(*ENV, "ALP_CONFIG")][2]), str(self.config))
        self.assertEqual(originals, {path: path.read_bytes() for path in originals})
        self.assertFalse(self.connect(all_worktrees=True)["restart_required"])
        self.assertFalse(self.home.exists())
        # Use the exact native server command, cwd and environment from the new checkout.
        tools = self.list_tools(fields, json.loads(fields[(*SERVER, "cwd")][2]))
        self.assertTrue({"session_context", "work_memory_read"} <= tools)

    def list_tools(self, fields, cwd, **overrides):
        env = dict(os.environ, CODEX_HOME=str(self.codex_home))
        env.pop("ALP_CONTEXT_HANDLE", None)
        for key in ("ALP_HOME", "ALP_CONFIG"):
            env[key] = json.loads(fields[(*ENV, key)][2])
        env.update(overrides)
        messages = [
            {"jsonrpc": "2.0", "method": "initialize", "id": 1,
             "params": {"protocolVersion": "2025-11-25", "capabilities": {},
                        "clientInfo": {"name": "checkout-test", "version": "1"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "method": "tools/list", "id": 2, "params": {}},
        ]
        response = subprocess.run([json.loads(fields[(*SERVER, "command")][2]),
                                   *json.loads(fields[(*SERVER, "args")][2])],
                                  cwd=cwd, env=env,
                                  input="\n".join(map(json.dumps, messages)) + "\n", encoding="utf-8",
                                  capture_output=True, check=True, timeout=30)
        tools = json.loads(response.stdout.splitlines()[-1])["result"]["tools"]
        return {tool["name"] for tool in tools}

    def test_catalog_validates_the_actual_checkout_before_opening_data(self):
        add = self.git_fixture()
        self.connect()
        linked = add("new linked branch")
        nested, artifact = linked / "src", linked / "build/local/demo"
        nested.mkdir()
        artifact.mkdir(parents=True)
        fields = self.fields(self.global_path)
        public = {"learning_panel_open"}
        fake, separate = self.root / "fake", nested / "separate"
        fake.mkdir()
        shutil.copyfile(linked / ".git", fake / ".git")
        (separate / ".git").mkdir(parents=True)
        for cwd in (self.root, fake, separate, artifact):
            with self.subTest(directory=cwd):
                self.assertEqual(self.list_tools(fields, cwd), public)
        other = self.root / "foreign"
        self.assertEqual(self.list_tools(fields, linked, ALP_HOME=str(other)), public)
        self.assertFalse(other.exists())
        self.assertEqual(self.list_tools(fields, linked, ALP_CONFIG=str(other / "config.json")), public)
        raw = self.project_path.read_bytes()
        for directive in (b'enabled = false', b'disabled_tools = ["task_update"]\nenabled = true',
                          b'enabled_tools = ["session_context"]\nenabled = true'):
            self.project_path.write_bytes(raw.replace(b"enabled = true", directive))
            self.assertEqual(self.list_tools(fields, nested), public)
        self.project_path.write_bytes(raw)
        local = nested / ".codex/config.toml"
        self.seed(local, '[mcp_servers.agent_learning]\nenabled=false\n')
        self.assertEqual(self.list_tools(fields, nested), public)
        self.seed(local, 'model = "local-choice"\n')
        self.assertFalse(self.home.exists())
        self.project_path.write_bytes(raw.replace(b"enabled = true", b"enabled = true\nstartup_timeout_sec = 30")
            + b'\n[mcp_servers.agent_learning.tools.session_context]\napproval_mode = "approve"\n')
        self.assertTrue(self.connect(check=True)["worktree_inheritance"])
        tools = self.list_tools(fields, nested)
        self.assertTrue({"session_context", "learning_status", "work_memory_read",
                         "learning_panel_open", "learning_panel_direct_action"} <= tools)
        self.assertFalse(any(name.startswith("admin_") for name in tools))
        self.assertNotIn(b"approval_mode", self.global_path.read_bytes())
        self.assertFalse((linked / ".codex").exists())

    def test_implicit_workspace_in_a_linked_subdirectory_checks_only_the_primary(self):
        add = self.git_fixture()
        current, other = add("current"), add("other")
        nested = current / "src"
        nested.mkdir()
        self.connect()
        path = current / ".codex/config.toml"
        with patch.object(Path, "cwd", return_value=nested):
            checked = connect(self.target, check=True, codex_home=self.codex_home)
            self.assertEqual(checked["changes_needed"], [])
            self.assertEqual(checked["workspace"], str(self.workspace))
            self.assertFalse(path.parent.exists())
            result = connect(self.target, codex_home=self.codex_home)
            self.assertEqual(result["changed_configs"], [])
            self.assertFalse(path.parent.exists())
            self.assertFalse((other / ".codex").exists())
            (linked_worktree_identity(current).git_dir / "commondir").write_bytes(b"..\n")
            with self.assertRaisesRegex(ContractError, "unverified Git checkout"):
                connect(self.target, codex_home=self.codex_home)
        with patch.object(Path, "cwd", return_value=self.root):
            self.assertEqual(connect(self.target, check=True, codex_home=self.codex_home, home=self.home,
                                     config=self.config)["workspace"], str(self.workspace))

    def test_consolidation_previews_and_backs_up_only_generated_files(self):
        add = self.git_fixture()
        old, custom = add("old"), add("custom")
        self.connect(all_worktrees=True)
        fresh = add("fresh")
        path, kept = (root / ".codex/config.toml" for root in (old, custom))
        original = path.read_bytes()
        edited = kept.read_bytes() + b'\n[unrelated]\nkey = "keep"\n'
        kept.write_bytes(edited)
        primary = self.project_path.read_bytes()
        checked = self.connect(consolidate_worktrees=True, check=True)
        self.assertEqual(checked["redundant_configs"], [str(path)])
        self.assertEqual(checked["preserved_configs"], [str(kept)])
        self.assertEqual(path.read_bytes(), original)
        self.assertFalse((fresh / ".codex").exists())
        self.assertIn("--consolidate-worktrees", checked["connect_argv"])
        result = self.connect(consolidate_worktrees=True)
        self.assertEqual(result["changed_configs"], [str(path)])
        self.assertFalse(path.exists())
        self.assertFalse((fresh / ".codex").exists())
        self.assertEqual(kept.read_bytes(), edited)
        self.assertEqual(self.project_path.read_bytes(), primary)
        backup = Path(result["backup_directory"])
        self.assertEqual((backup / "0.toml").read_bytes(), original)
        self.assertEqual(json.loads((backup / "paths.json").read_text(encoding="utf-8")), [str(path)])
        self.assertFalse(self.connect(consolidate_worktrees=True)["restart_required"])
        self.assertFalse(self.home.exists())
        with self.assertRaises(ContractError):
            self.connect(all_worktrees=True, consolidate_worktrees=True)

    def test_cleanup_requires_current_host_wiring_and_never_rewrites_it(self):
        checkout = self.git_fixture()("old checkout")
        self.connect(all_worktrees=True)
        path = checkout / ".codex/config.toml"
        original = path.read_bytes()
        legacy = self.global_path.read_bytes().replace(b', "--inherit-worktrees"', b"")
        self.global_path.write_bytes(legacy)
        with self.assertRaisesRegex(ContractError, "preserved"):
            self.connect(consolidate_worktrees=True)
        self.assertEqual(self.global_path.read_bytes(), legacy)
        self.assertEqual(path.read_bytes(), original)
        with patch("agent_learning.codex_connect.registered_worktrees",
                   side_effect=AssertionError("ordinary connection enumerated branches")):
            self.assertEqual(self.connect()["changed_configs"], [str(self.global_path)])
        self.assertEqual(path.read_bytes(), original)
        saved = {}
        for parent in (self.global_path, self.project_path):
            saved[parent] = parent.read_bytes().replace(b'enabled = true', b'enabled = true   # keep')
            parent.write_bytes(saved[parent])
        checked = self.connect(consolidate_worktrees=True, check=True)
        self.assertEqual(checked["changes_needed"], [str(path)])
        self.assertEqual(checked["worktrees"][1]["status"], "redundant")
        result = subprocess.run(checked["connect_argv"], cwd=checkout, capture_output=True,
                                timeout=30, check=True)
        self.assertEqual(json.loads(result.stdout)["worktrees"][1]["status"], "inherited")
        self.assertFalse(path.exists())
        self.assertEqual(saved, {p: p.read_bytes() for p in saved})
        self.assertFalse(self.home.exists())

    def test_consolidation_rolls_back_when_another_registration_changes(self):
        add = self.git_fixture()
        first, second = add("first"), add("second")
        self.connect(all_worktrees=True)
        paths = [w / ".codex/config.toml" for w in (first, second)]
        originals = {p: p.read_bytes() for p in paths}
        unlink = Path.unlink
        def change_registration(path, *args, **kwargs):
            unlink(path, *args, **kwargs)
            if path == paths[0]:
                (linked_worktree_identity(second).git_dir / "commondir").write_bytes(b"..\n")
        with patch.object(Path, "unlink", change_registration):
            with self.assertRaisesRegex(ContractError, "changed during connection"):
                self.connect(consolidate_worktrees=True)
        self.assertEqual(originals, {p: p.read_bytes() for p in paths})

    def test_consolidation_preserves_disabled_or_different_connections(self):
        checkout = self.git_fixture()("private")
        self.connect(all_worktrees=True)
        path = checkout / ".codex/config.toml"
        original = path.read_bytes()
        for old, new in ((b"enabled = true", b"enabled = false"), (b"settings.json", b"custom.json"),
                         (b"--panel-installation", b"--plugin-installation")):
            edited = original.replace(old, new)
            self.assertNotEqual(original, edited)
            path.write_bytes(edited)
            result = self.connect(consolidate_worktrees=True)
            self.assertEqual(result["preserved_configs"], [str(path)])
            self.assertEqual(path.read_bytes(), edited)

    def test_consolidation_refuses_disabled_or_restricted_parent(self):
        checkout = self.git_fixture()("legacy")
        self.connect(all_worktrees=True)
        path = checkout / ".codex/config.toml"
        original = path.read_bytes()
        for parent in (self.project_path, self.global_path):
            raw = parent.read_bytes()
            for directive in (b'enabled = false', b'enabled = true\ndisabled_tools = ["task_update"]'):
                edited = raw.replace(b'enabled = true', directive)
                parent.write_bytes(edited)
                with self.assertRaisesRegex(ContractError, "preserved"):
                    self.connect(consolidate_worktrees=True)
                self.assertEqual(parent.read_bytes(), edited)
                self.assertEqual(path.read_bytes(), original)
            parent.write_bytes(raw)

    def test_consolidation_preserves_an_edit_while_backing_up(self):
        checkout = self.git_fixture()("edited")
        self.connect(all_worktrees=True)
        path = checkout / ".codex/config.toml"
        original = path.read_bytes()
        edited = original + b"\n# concurrent change\n"

        def write(destination, raw):
            _write_atomic(destination, raw)
            if destination.name == "0.toml":
                path.write_bytes(edited)

        with patch("agent_learning.codex_connect._write_atomic", side_effect=write):
            with self.assertRaisesRegex(ContractError, "changed during consolidation"):
                self.connect(consolidate_worktrees=True)
        self.assertEqual(path.read_bytes(), edited)

    def test_batch_reports_stale_registrations_and_never_creates_forged_targets(self):
        valid = self.git_fixture()("valid")
        spoof = self.root / "spoof"
        spoof.mkdir()
        shutil.copyfile(valid / ".git", spoof / ".git")
        stale = self.workspace / ".git/worktrees/stale/gitdir"
        self.seed(stale, str(spoof / ".git") + "\n")
        result = self.connect(all_worktrees=True)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["skipped_registrations"], ["stale"])
        self.assertTrue((valid / ".codex/config.toml").is_file())
        self.assertFalse((spoof / ".codex").exists())
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["--workspace", str(self.workspace), "codex-connect", "--installation",
                str(self.target), "--codex-home", str(self.codex_home), "--all-worktrees", "--check"]), 1)

    def test_batch_preserves_foreign_project_binding_and_http_server_without_partial_writes(self):
        add = self.git_fixture()
        first, conflict = add("first"), add("other")
        self.connect()
        path = conflict / ".codex/config.toml"
        primary = self.project_path.read_text(encoding="utf-8")
        foreign = primary.replace(json.dumps(str(self.workspace), ensure_ascii=False), json.dumps(str(conflict)))
        foreign = foreign.replace(json.dumps(str(self.target)), json.dumps(str(self.root / "another export")))
        for configuration in (primary, foreign, '[mcp_servers.agent_learning]\nurl = "http://localhost"\n'):
            with self.subTest(configuration=configuration):
                self.seed(path, configuration)
                with self.assertRaisesRegex(ContractError, "preserved"):
                    self.connect(all_worktrees=True)
                self.assertEqual(path.read_text(encoding="utf-8"), configuration)
                self.assertFalse((first / ".codex/config.toml").exists())
        with self.assertRaisesRegex(ContractError, "separate"):
            connect(self.target, self.workspace, all_worktrees=True, codex_home=first / ".codex")

    def test_batch_revalidates_git_metadata_and_rolls_back_prior_writes(self):
        add = self.git_fixture()
        first, second = add("first"), add("second")
        first_path = first / ".codex/config.toml"
        self.seed(first_path, "# keep this\n")
        original = first_path.read_bytes()

        def write(path, raw):
            _write_atomic(path, raw)
            if path == first_path and raw != original:
                (linked_worktree_identity(second).git_dir / "commondir").write_bytes(b"..\n")

        with patch("agent_learning.codex_connect._write_atomic", side_effect=write):
            with self.assertRaisesRegex(ContractError, "changed during connection"):
                self.connect(all_worktrees=True)
        self.assertEqual(first_path.read_bytes(), original)
        for path in (self.project_path, self.global_path, second / ".codex/config.toml"):
            self.assertFalse(path.exists())

    def test_cli_exposes_explicit_connection_and_read_only_check(self):
        args = parser().parse_args(["codex-connect", "--installation", "export", "--check"])
        self.assertTrue(args.check)
        with patch("agent_learning.codex_connect.connect", return_value={"status": "connected"}) as method, redirect_stdout(io.StringIO()):
            self.assertEqual(main(["--workspace", "project", "codex-connect", "--installation", "export", "--check"]), 0)
        self.assertEqual(method.call_args.kwargs["check"], True)


if __name__ == "__main__":
    unittest.main()
