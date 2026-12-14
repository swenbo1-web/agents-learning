"""文件关系只解释明确目标，不读取正文或执行命令。"""
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agent_learning.work_files import (checkout_key, checkout_root, current_file_version, file_links_from_payload,
                                       normalize_file_target)


def windows_short_path(test, path):
    from ctypes import WinDLL, create_unicode_buffer, wintypes

    get_short_name = WinDLL("kernel32").GetShortPathNameW
    get_short_name.argtypes = (wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD)
    get_short_name.restype = wintypes.DWORD
    buffer = create_unicode_buffer(32768)
    if not 0 < get_short_name(str(path), buffer, len(buffer)) < len(buffer):
        test.skipTest("Windows volume did not provide a short path")
    alias = Path(buffer.value)
    if alias.name.casefold() == path.name.casefold():
        test.skipTest("8.3 alias generation is disabled on this volume")
    test.assertTrue(alias.samefile(path))
    return alias


class WorkFileTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "project"
        self.root.mkdir()

    def test_same_relative_file_is_distinct_in_other_checkout(self):
        other = Path(self.temp.name) / "other"
        other.mkdir()
        a = normalize_file_target("src/a.py", self.root)
        b = normalize_file_target("src/a.py", other)
        self.assertEqual(a["relative_path"], b["relative_path"])
        self.assertNotEqual(a["checkout_key"], b["checkout_key"])
        self.assertEqual(a["version"]["status"], "unavailable")

    def test_outside_path_url_and_nul_are_rejected(self):
        for target in ("../outside.py", "https://example.org/a.py", "bad\0path"):
            self.assertIsNone(normalize_file_target(target, self.root))

    def test_known_checkout_resolves_each_target_without_resolving_the_same_cwd(self):
        root = self.root.resolve()
        key = checkout_key(root)
        roots = [{"path": str(root), "checkout_key": key, "primary": True}]
        first, second = root / "a.py", root / "b.py"
        first.write_text("one", encoding="utf-8")
        second.write_text("two", encoding="utf-8")
        seen, resolve = [], Path.resolve
        def observe(path, *args, **kwargs):
            seen.append(path)
            return resolve(path, *args, **kwargs)
        with patch.object(Path, "resolve", observe):
            for target in (first, second):
                fact = current_file_version(target.name, root, file_checkout=key, roots=roots)
                self.assertEqual(fact["status"], "stat_observed")
            self.assertNotIn(root, seen)
            self.assertIn(first, seen)
            self.assertIn(second, seen)
            self.assertIsNone(normalize_file_target(str(root.parent / "other.py"), root, roots=roots))
            item = normalize_file_target("b.py", root, roots=roots)
            self.assertIn(root, seen)
            self.assertEqual(item["relative_path"], second.name)

    def test_symlink_outside_workspace_is_rejected(self):
        outside = Path(self.temp.name) / "outside"
        outside.mkdir()
        try:
            (self.root / "link").symlink_to(outside, target_is_directory=True)
        except OSError as error:
            self.skipTest(str(error))
        self.assertIsNone(normalize_file_target("link/a.py", self.root))

    def test_native_antigravity_fields_and_stat_are_bounded(self):
        path = self.root / "a.py"
        path.write_text("private source body", encoding="utf-8")
        result = file_links_from_payload("replace_file_content", {"TargetFile": str(path)}, self.root)
        self.assertEqual(result[0]["relation"], "write_target")
        self.assertEqual(result[0]["version"]["status"], "stat_observed")
        self.assertIsNone(result[0]["version"]["content_hash"])
        self.assertNotIn("private source body", repr(result))

    def test_patch_explicit_headers_include_move_target(self):
        patch = "*** Begin Patch\n*** Update File: src/a.py\n*** Move to: src/b.py\n@@\n-x\n+y\n*** End Patch"
        result = file_links_from_payload("functions.apply_patch", patch, self.root)
        self.assertEqual([r["relative_path"] for r in result], ["src/a.py", "src/b.py"])
        self.assertTrue(all(r["relation"] == "write_target" for r in result))

    def test_only_explicit_single_read_shell_commands_are_supported(self):
        for command in ('cat "src/a.py"', 'Get-Content -LiteralPath "src/a.py"'):
            result = file_links_from_payload("exec_command", {"cmd": command}, self.root)
            self.assertEqual(result[0]["relative_path"], "src/a.py")
        for command in ("cat a.py | sort", "cat $HOME/a.py", "python -c 'open(a.py)'", "cat a.py b.py"):
            self.assertEqual(file_links_from_payload("exec_command", {"cmd": command}, self.root), [])

    def test_directory_fields_are_not_file_targets(self):
        self.assertEqual(file_links_from_payload("exec_command", {"cwd": str(self.root)}, self.root), [])

    def test_sensitive_names_and_roots_are_not_project_file_context(self):
        for path in (".env", ".env.local", "auth.json", "credentials.json", "secrets/config.json",
                     ".git/config", ".ssh/id_rsa", "private.pem"):
            self.assertIsNone(normalize_file_target(path, self.root))
        self.assertIsNotNone(normalize_file_target("config.json", self.root))

    def test_shell_relative_target_uses_explicit_command_workdir(self):
        result = file_links_from_payload("exec_command", {"cmd": "cat a.py", "workdir": "src"}, self.root)
        self.assertEqual(result[0]["relative_path"], "src/a.py")
        native = file_links_from_payload("run_command", {"CommandLine": "cat a.py", "Cwd": str(self.root / "src")}, self.root)
        self.assertEqual(native[0]["relative_path"], "src/a.py")
        self.assertEqual(file_links_from_payload("exec_command", {"cmd": "cat a.py", "cwd": "../outside"}, self.root), [])

    def test_git_subdirectories_share_checkout_identity_but_worktrees_do_not(self):
        (self.root / ".git").mkdir()
        source = self.root / "src"
        source.mkdir()
        tree = Path(self.temp.name) / "worktree"
        tree.mkdir()
        (tree / ".git").write_text("gitdir: ../project/.git/worktrees/tree", encoding="utf-8")
        self.assertEqual(checkout_root(source), self.root.resolve())
        self.assertEqual(checkout_key(source), checkout_key(self.root))
        self.assertNotEqual(checkout_key(tree), checkout_key(self.root))
        file = normalize_file_target("a.py", source)
        self.assertEqual(file["relative_path"], "src/a.py")
        parent = normalize_file_target("../README.md", source)
        self.assertEqual(parent["relative_path"], "README.md")

    def test_git_shell_relative_directory_stays_relative_to_actual_cwd(self):
        (self.root / ".git").mkdir()
        source = self.root / "src"
        source.mkdir()
        result = file_links_from_payload("exec_command", {"cmd": "cat a.py", "workdir": "components"}, source)
        self.assertEqual(result[0]["relative_path"], "src/components/a.py")


@unittest.skipUnless(os.name == "nt", "requires Windows short filenames")
class WindowsShortPathTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.long_parent = Path(temp.name) / "long parent directory"
        self.checkout = self.long_parent / "long repository directory"
        self.checkout.mkdir(parents=True)
        (self.checkout / ".git").mkdir()
        self.short_checkout = windows_short_path(self, self.checkout)

    def test_short_name_and_mixed_alias_preserve_file_identity(self):
        folder = self.checkout / "working source directory"
        folder.mkdir()
        path = folder / "file with a long name.py"
        path.write_text("example", encoding="utf-8")
        expected = normalize_file_target(str(path), self.checkout)
        self.assertEqual(normalize_file_target(str(windows_short_path(self, path)), self.checkout), expected)
        mixed = windows_short_path(self, self.long_parent) / self.checkout.name / folder.name / path.name
        self.assertEqual(normalize_file_target(str(mixed), self.short_checkout), expected)
        self.assertEqual(checkout_key(self.short_checkout), checkout_key(self.checkout))

    def test_short_workdir_and_nonexistent_target_resolve_under_the_checkout(self):
        destination = self.short_checkout / "working source directory" / "new-file.py"
        item = normalize_file_target(str(destination), self.checkout, observe_version=False)
        self.assertEqual(item["relative_path"], "working source directory/new-file.py")
        links = file_links_from_payload("exec_command", {"cmd": "cat new-file.py", "workdir": str(destination.parent)},
                                        self.checkout, observe_version=False)
        self.assertEqual(links[0]["relative_path"], item["relative_path"])
        self.assertEqual(links[0]["checkout_key"], item["checkout_key"])

    def test_unapproved_root_reparse_and_sensitive_aliases_stay_blocked(self):
        other = self.long_parent / "unapproved worktree directory"
        other.mkdir()
        (other / ".git").write_text("gitdir: elsewhere", encoding="utf-8")
        other_alias = windows_short_path(self, other)
        self.assertIsNone(normalize_file_target(str(other_alias / "same.py"), self.checkout))
        self.assertNotEqual(checkout_key(other_alias), checkout_key(self.checkout))

        credential_file = self.checkout / "credentials.json"
        credential_file.write_text("{}", encoding="utf-8")
        self.assertIsNone(normalize_file_target(str(windows_short_path(self, credential_file)), self.checkout))

        prefix = self.short_checkout.parent
        original_lstat = Path.lstat

        def lstat(path):
            if path == prefix:
                return SimpleNamespace(st_file_attributes=0x400, st_mode=0)
            return original_lstat(path)

        with patch.object(Path, "lstat", lstat):
            self.assertIsNone(normalize_file_target(str(self.short_checkout / "same.py"), self.checkout))
            self.assertEqual(file_links_from_payload("exec_command", {"cmd": "cat same.py",
                "workdir": str(self.short_checkout)}, self.checkout), [])


if __name__ == "__main__":
    unittest.main()
