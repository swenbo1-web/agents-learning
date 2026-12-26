"""A guarded replacement must leave an observed live installation intact."""
import contextlib
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

from agent_learning import cli, upgrade_activity as activity
from agent_learning.antigravity import AntigravityAdapter
from agent_learning.dsh import DshAdapter
from agent_learning.install import install
from agent_learning.install_update import snapshot
from agent_learning.runtime import ContractError, Runtime
from agent_learning.upgrade_activity import LOOKBACK_SECONDS, upgrade_activity


class UpgradeActivityTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="upgrade-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.workspace = root / "workspace"
        self.workspace.mkdir()
        self.home = root / "home"
        self.store = root / "releases"
        self.target = root / "plugin"

    def runtime(self, host="codex", instance="default"):
        r = Runtime(self.home, config={"admin": {"enabled": False}, "scheduler": {"enabled": False}},
                    host=host, host_instance=instance)
        self.addCleanup(r.close)
        return r

    def event(self, r, kind, payload=None, *, name="reader", workspace=None, agent=None):
        project = r.project(workspace or self.workspace)
        conversation = r.host_conversation(name)
        with r.transaction():
            r.bind_session(project, conversation)
            event, _ = r._event(project, conversation, kind, payload or {}, agent_id=agent)
        return event["id"]

    def test_all_profiles_keep_the_old_export_until_their_own_turn_ends(self):
        for host in ("codex", "dsh", "antigravity"):
            with self.subTest(host=host):
                target = self.target.with_name(host)
                binding = {} if host == "codex" else {"workspace": self.workspace, "home": self.home}
                old = install(target, runtime_store=self.store, host=host, hook_mode="observe", **binding)
                (target / "private.txt").write_text("keep", encoding="utf-8")
                before = snapshot(target)
                r = self.runtime(host)
                self.event(r, "UserPromptSubmit", {"prompt": "private-test-marker"})
                self.event(r, "Stop", agent="child")
                if host == "antigravity":
                    self.event(r, "AntigravityStop", {"fullyIdle": False})
                    self.event(r, "Stop")
                changes = r.db.total_changes
                data_version = r.db.execute("PRAGMA data_version").fetchone()[0]
                options = dict(host=host, upgrade=True, hook_mode="enforce", defer_if_active=True, home=self.home,
                               expected_release_id=old["release_id"])
                result = install(target, **options)
                self.assertEqual(result["status"], "deferred")
                self.assertEqual(result["reason"], "recent_host_activity")
                self.assertEqual(result["release_id"], old["release_id"])
                self.assertFalse(result["hook_review_required"] or result["host_reload_required"])
                self.assertNotIn("backup_directory", result)
                self.assertNotIn("private-test-marker", json.dumps(result))
                self.assertEqual(snapshot(target), before)
                self.assertEqual(r.db.total_changes, changes)
                self.assertEqual(r.db.execute("PRAGMA data_version").fetchone()[0], data_version)
                if host == "antigravity":
                    self.event(r, "AntigravityStop", {"fullyIdle": True})
                else:
                    self.event(r, "Interrupt" if host == "dsh" else "Stop")
                result = install(target, **options)
                self.assertEqual(result["status"], "updated")
                self.assertEqual(result["activity_check"]["state"], "quiet")
                self.assertTrue(result["host_reload_required"])
                self.assertEqual(snapshot(Path(result["backup_directory"])), before)
                self.assertEqual((target / "private.txt").read_text(encoding="utf-8"), "keep")

    def test_native_adapters_and_work_in_another_host(self):
        codex = self.runtime()
        raw = dict(cwd=str(self.workspace), session_id="reader", turn_id="first")
        codex.handle_hook(dict(raw, hook_event_name="UserPromptSubmit", prompt="Inspect only"))
        ag = AntigravityAdapter(self.runtime("antigravity"), self.workspace)
        ag_raw = dict(workspacePaths=[str(self.workspace)], conversationId="reader")
        ag.handle("PreInvocation", dict(ag_raw, initialNumSteps=1, invocationNum=1))
        dsh = DshAdapter(self.runtime("dsh"), self.workspace)
        native = dict(sessionId="reader", dsh_bridge_instance="a" * 32)
        start = dsh.handle("SessionStart", dict(native, source="startup"))
        native.update(dsh_trajectory=start["dsh_trajectory"], turn=1)
        user = dsh.handle("UserPromptSubmit", dict(native, prompt="Inspect only"))
        native.update(dsh_trajectory=user.get("dsh_trajectory", native["dsh_trajectory"]))

        def states():
            return [upgrade_activity(self.home, host, {"workspace": str(self.workspace)})["state"]
                    for host in ("codex", "dsh", "antigravity")]
        self.assertEqual(states(), ["active", "active", "active"])
        codex.handle_hook(dict(raw, hook_event_name="Stop", last_assistant_message="Complete"))
        ag.handle("Stop", dict(ag_raw, executionNum=1, fullyIdle=False, terminationReason="model_stop"))
        self.assertEqual(states(), ["quiet", "active", "active"])
        dsh.handle("Stop", dict(native, lastAssistantMessage="Complete"))
        ag.handle("Stop", dict(ag_raw, executionNum=2, fullyIdle=True, terminationReason="model_stop"))
        self.assertEqual(states(), ["quiet", "quiet", "quiet"])

    def test_dsh_multi_project_and_unbound_scope_exclude_other_instances(self):
        other = self.workspace.with_name("other")
        other.mkdir()
        r = self.runtime("dsh")
        self.event(r, "SessionStart")
        self.event(self.runtime("dsh", "alternate"), "UserPromptSubmit")
        self.event(r, "PreToolUse", workspace=other, name="second")
        one = dict(workspace=str(self.workspace))
        both = dict(workspaces=[str(self.workspace), str(other)])
        with patch("agent_learning.upgrade_activity._MAX_SESSIONS", 1):
            self.assertEqual(upgrade_activity(self.home, "dsh", one)["state"], "quiet")
        self.assertEqual(upgrade_activity(self.home, "dsh", both)["state"], "active")
        self.assertEqual(upgrade_activity(self.home, "dsh", {})["state"], "active")
        unknown = {"workspace": str(self.workspace.with_name("unregistered"))}
        self.assertEqual(upgrade_activity(self.home, "dsh", unknown)["state"], "unknown")
        self.event(r, "Stop", workspace=other, name="second")
        self.assertEqual(upgrade_activity(self.home, "dsh", both)["state"], "quiet")

    def test_codex_panel_does_not_hide_another_project_and_stale_activity_is_bounded(self):
        other = self.workspace.with_name("other")
        other.mkdir()
        r = self.runtime()
        self.event(r, "Stop")
        event = self.event(r, "PostToolUse", workspace=other, name="other")
        receipt = {"panel_workspace": str(self.workspace)}
        self.assertEqual(upgrade_activity(self.home, "codex", receipt)["state"], "active")
        with r.transaction():
            r.db.execute("UPDATE events SET created=? WHERE id=?", (time.time() - LOOKBACK_SECONDS - 5, event))
        self.assertEqual(upgrade_activity(self.home, "codex", receipt)["state"], "quiet")
        with patch("agent_learning.upgrade_activity._MAX_SESSIONS", 1):
            self.assertEqual(upgrade_activity(self.home, "codex", receipt)["state"], "unknown")

    def test_codex_check_budget_is_not_used_by_foreign_hosts_or_instances(self):
        self.event(self.runtime(), "Stop")
        self.event(self.runtime("codex", "second"), "UserPromptSubmit")
        self.event(self.runtime("antigravity"), "AntigravityPublicInput")
        self.event(self.runtime("dsh"), "PreToolUse")
        with patch("agent_learning.upgrade_activity._MAX_SESSIONS", 1):
            self.assertEqual(upgrade_activity(self.home, "codex", {})["state"], "quiet")

    def test_locked_or_unrecognized_database_is_unknown(self):
        self.home.mkdir()
        with contextlib.closing(sqlite3.connect(self.home / "runtime.sqlite3")) as db:
            db.execute("PRAGMA user_version=999")
            self.assertEqual(upgrade_activity(self.home, "codex", {})["reason"], "unsupported_schema")
            self.assertEqual(activity.codex_upgrade_check(self.home, offline_rollout=True)["status"], "deferred")
            db.execute("BEGIN EXCLUSIVE")
            self.assertEqual(upgrade_activity(self.home, "codex", {})["reason"], "database_unavailable")
            self.assertEqual(activity.codex_upgrade_check(self.home, offline_rollout=True)["status"], "deferred")
            self.assertTrue(db.in_transaction)

    def test_cache_check_cannot_claim_an_empty_or_misdirected_history_is_quiet(self):
        def check(*args):
            output = io.StringIO()
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
                code = cli.main([*args, "codex-upgrade-check"])
            return code, json.loads(output.getvalue())

        for opts in (["--home", "."], ["--host", "dsh"], ["--host-instance", "other"]):
            self.assertEqual(check(*opts)[0], 1)
        self.assertEqual(check("--home", str(self.home))[0], 3)
        self.assertFalse(self.home.exists())
        self.event(self.runtime("dsh"), "Stop")
        code, result = check("--home", str(self.home))
        self.assertEqual((code, result["activity_check"]["reason"]), (3, "no_host_sessions"))
        self.assertEqual(activity.codex_upgrade_check(self.home, offline_rollout=True)["status"], "offline")
        self.event(self.runtime(), "Stop")
        with patch.dict(os.environ, {"ALP_HOME": str(self.home)}):
            self.assertEqual(check()[0], 0)

    @unittest.skipUnless(os.name == "nt", "Windows short path aliases")
    def test_short_workspace_name_finds_the_registered_project(self):
        import ctypes

        workspace = self.workspace.with_name("workspace with a long name")
        workspace.mkdir()
        alias = ctypes.create_unicode_buffer(32768)
        size = ctypes.windll.kernel32.GetShortPathNameW(str(workspace), alias, len(alias))
        if not 0 < size < len(alias) or Path(alias.value) == workspace:
            self.skipTest("short names are disabled on this volume")
        self.assertEqual(Path(alias.value).resolve(), workspace.resolve())
        for host in ("dsh", "antigravity"):
            with self.subTest(host=host):
                r = self.runtime(host)
                self.event(r, "UserPromptSubmit", workspace=workspace)
                observed = upgrade_activity(self.home, host, {"workspace": alias.value})
                self.assertEqual(observed["state"], "active", observed)

    def test_relative_binding_cannot_inherit_the_installers_workspace(self):
        self.event(self.runtime("dsh"), "Stop")
        with patch("os.getcwd", return_value=str(self.workspace)):
            result = upgrade_activity(self.home, "dsh", {"workspace": "."})
        self.assertEqual(result["reason"], "unregistered_workspace")

    def test_legacy_json_catalog_recovery_stays_read_only_on_the_same_snapshot(self):
        r = self.runtime()
        self.event(r, "UserPromptSubmit")
        before = r.db.execute("PRAGMA data_version").fetchone()[0]
        observed = []
        original = activity._observe

        def probe(db, *args):
            self.assertTrue(db.in_transaction)
            for flag, expected in (("query_only", 1), ("trusted_schema", 0), ("writable_schema", 0)):
                self.assertEqual(db.execute("PRAGMA " + flag).fetchone()[0], expected)
            observed.append((db, args[-1]))
            if len(observed) == 1:
                raise sqlite3.DatabaseError("malformed database schema (review_receipts_candidate_origin)"
                                            " - unsafe use of json_extract()")
            self.assertEqual(db.total_changes, 0)
            return original(db, *args)

        with patch.object(activity, "_observe", side_effect=probe):
            result = upgrade_activity(self.home, "codex", {})
        self.assertEqual(result["state"], "active", result)
        self.assertEqual(len(observed), 2)
        self.assertEqual(observed[0], observed[1])
        self.assertEqual(r.db.execute("PRAGMA data_version").fetchone()[0], before)

    def test_unknown_schema_error_never_retries_or_reports_quiet(self):
        self.event(self.runtime(), "Stop")
        for reason in ("malformed database schema (unrelated) - unsafe use of json_extract()",
                       "malformed database schema (review_receipts_candidate_origin) - unsafe use of other()",
                       "database disk image is malformed"):
            with self.subTest(reason=reason), patch.object(
                    activity, "_observe", side_effect=sqlite3.DatabaseError(reason)) as observe:
                self.assertEqual(upgrade_activity(self.home, "codex", {})["state"], "unknown")
                self.assertEqual(observe.call_count, 1)

    def test_legacy_index_with_changed_definition_cannot_clear_upgrade_guard(self):
        r = self.runtime()
        self.event(r, "Stop")
        self.assertEqual(upgrade_activity(self.home, "codex", {})["state"], "quiet")
        with r.transaction():
            r.db.execute("DROP INDEX review_receipts_candidate_origin")
            r.db.execute("CREATE INDEX review_receipts_candidate_origin "
                         "ON review_receipts(project,json_extract(response,'$.changed'),created DESC) "
                         "WHERE decision='candidate'")
        with contextlib.closing(sqlite3.connect(":memory:")) as probe:
            probe.execute("PRAGMA trusted_schema=OFF")
            probe.execute("CREATE TABLE t(body)")
            try:
                probe.execute("CREATE INDEX probe_json ON t(json_extract(body,'$.changed'))")
            except sqlite3.OperationalError as exc:
                self.assertIn("unsafe use of json_extract()", str(exc))
            else:
                self.skipTest("native JSON indexes need no compatibility handling")
        self.assertEqual(upgrade_activity(self.home, "codex", {})["state"], "unknown")

    def test_cli_missing_database_does_not_initialize_it_or_claim_an_upgrade(self):
        install(self.target, runtime_store=self.store, hook_mode="observe")
        before = snapshot(self.target)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(["--home", str(self.home), "install", str(self.target), "--upgrade",
                             "--defer-if-active", "--hook-mode", "enforce"])
        self.assertEqual(code, 3)
        self.assertEqual(json.loads(out.getvalue())["reason"], "activity_unavailable")
        self.assertFalse(self.home.exists())
        self.assertEqual(snapshot(self.target), before)

    def test_noop_and_ordinary_upgrade_do_not_connect_to_storage(self):
        install(self.target, runtime_store=self.store, hook_mode="observe")
        with patch.object(sqlite3, "connect", side_effect=AssertionError("unexpected database access")):
            result = install(self.target, upgrade=True, defer_if_active=True, home=self.home)
            self.assertEqual(result["status"], "unchanged")
            self.assertEqual(install(self.target, upgrade=True, hook_mode="enforce")["status"], "updated")

    def test_check_only_home_does_not_pin_an_unbound_dsh_bundle(self):
        install(self.target, runtime_store=self.store, host="dsh", hook_mode="observe")
        self.event(self.runtime("dsh"), "Stop")
        result = install(self.target, host="dsh", upgrade=True, defer_if_active=True,
                         home=self.home, hook_mode="enforce")
        self.assertEqual(result["status"], "updated")
        receipt = json.loads((self.target / "runtime-release.json").read_text(encoding="utf-8"))
        self.assertNotIn("home", receipt)
        self.assertNotIn("workspace", receipt)

    def test_guard_requires_upgrade_and_cannot_move_data_binding(self):
        with self.assertRaises(ContractError):
            install(self.target, defer_if_active=True, home=self.home, runtime_store=self.store)
        install(self.target, runtime_store=self.store, workspace=self.workspace, home=self.home, host="dsh")
        with self.assertRaises(ContractError):
            install(self.target, upgrade=True, defer_if_active=True, host="dsh", home=self.home.parent / "other")
