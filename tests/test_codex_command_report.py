"""A Codex command result and a plugin receipt are independent observations."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

from agent_learning import cli, codex_command_items as items, codex_command_report as report
from agent_learning.runtime import ContractError, digest
from tests import test_module2_integration as fixtures


class CommandReportTests(unittest.TestCase):
    hook = fixtures.Module2IntegrationTests.hook

    def setUp(self):
        fixtures.Module2IntegrationTests.setUp(self)
        # Windows TEMP can be an alias. The simulated thread and its executable
        # must use the same physical workspace as the command report.
        self.workspace = self.workspace.resolve(strict=True)

    def call(self, key, response="Exit code: 0\nPRIVATE", turn="turn", name="Bash", **fields):
        base = dict(turn_id=turn, tool_name=name, tool_use_id=key, **fields)
        self.hook("PreToolUse", tool_input={"command": "PRIVATE"}, **base)
        if response is not None:
            self.hook("PostToolUse", tool_response=response, **base)

    def item(self, key, code=0, *, status=None, duration=1500, turn="turn", kind="commandExecution"):
        return {"turnId": turn, "item": {"type": kind, "id": key, "cwd": str(self.workspace),
                "status": status or ("completed" if code == 0 else "failed"), "durationMs": duration,
                "exitCode": code, "command": "PRIVATE", "aggregatedOutput": "PRIVATE"}}

    def audit(self, *pages, workspace=None, conversation="chat", turn="turn", thread=None):
        pages = iter(pages)
        def rpc(method, params):
            if method == "thread/read":
                self.assertEqual(params, {"threadId": conversation, "includeTurns": False})
                return {"thread": thread or {"id": conversation, "cwd": str(self.workspace)}}
            self.assertEqual(method, "thread/items/list")
            self.assertEqual(params["threadId"], conversation)
            self.assertEqual(params["turnId"], turn)
            return next(pages)
        def fake(cli, cwd, consume):
            return consume(rpc)
        before = self.r.db.total_changes
        with patch.object(report, "with_app_server", side_effect=fake):
            result = report.command_report(self.r.home, workspace or self.workspace, conversation, turn, "unused")
        self.assertEqual(self.r.db.total_changes, before)
        self.assertNotIn("PRIVATE", json.dumps(result))
        return result

    def test_native_exit_codes_are_separate_from_string_output_and_receipt_time(self):
        self.call("false_success")
        self.call("false_failure", '{"exitCode":1}')
        self.call("known", {"exit_code": 0})
        self.call("pending", None)
        now = time.time()
        op = digest(["chat", "false_failure"])
        self.r.db.execute("UPDATE events SET created=? WHERE operation=? AND type='PreToolUse'", (now-184, op))
        self.r.db.execute("UPDATE events SET created=? WHERE operation=? AND type='PostToolUse'", (now, op))
        result = self.audit({"data": [self.item("known"), self.item("false_success", 1)], "nextCursor": "page"},
                            {"data": [self.item("false_failure", duration=69093), self.item("pending")]})
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["resolved_post_unknown"], {"failed": 1, "succeeded": 1})
        self.assertEqual(result["by_hook"], {"post_unknown": 2, "succeeded": 1, "awaiting_post": 1})
        self.assertEqual(result["by_native"], {"failed": 1, "succeeded": 3})
        self.assertEqual(result["native_failure_examples"], [{"operation": digest(["chat", "false_success"])[:16],
                         "exit_code": 1, "duration_ms": 1500, "hook": "post_unknown"}])
        self.assertEqual(result["native_terminal_without_post"], {"awaiting_post": 1})
        self.assertEqual(result["long_intervals"][0]["pre_to_post_ms"], 184000)
        self.assertEqual(result["long_intervals"][0]["duration_ms"], 69093)
        self.assertTrue(result["read_only"])
        self.assertEqual(self.r.db.execute("SELECT count(*) FROM operations WHERE state='unknown'").fetchone()[0], 2)
        self.assertEqual(self.r.db.execute("SELECT count(*) FROM problems").fetchone()[0], 0)

    def test_only_a_subsequent_same_command_in_the_same_task_counts(self):
        self.call("failed")
        self.call("succeeded")
        first = self.item("failed", 1)
        second = self.item("succeeded")
        matched = self.audit({"data": [second, first]})
        self.assertEqual(matched["later_same_command_successes"], 1)
        for field in ("command", "cwd"):
            changed = self.item("succeeded")
            changed["item"][field] += "2"
            self.assertEqual(self.audit({"data": [changed, first]})["later_same_command_successes"], 0)
        self.r.task_update(self.p, "chat", "replacement", new_task=True)
        self.call("different")
        result = self.audit({"data": [first, self.item("different")]})
        self.assertEqual(result["later_same_command_successes"], 0)

    def test_overlapping_commands_are_not_retries(self):
        self.hook("PreToolUse", tool_name="Bash", tool_use_id="one", turn_id="turn",
                  tool_input={"command": "PRIVATE"})
        self.call("two")
        self.hook("PostToolUse", tool_name="Bash", tool_use_id="one", turn_id="turn", tool_response="PRIVATE")
        result = self.audit({"data": [self.item("one", 1), self.item("two")]})
        self.assertEqual(result["resolved_post_unknown"], {"failed": 1, "succeeded": 1})
        self.assertEqual(result["later_same_command_successes"], 0)

    def test_closed_without_post_is_not_synthesized_even_when_host_reports_success(self):
        self.hook("UserPromptSubmit", turn_id="turn", prompt="PRIVATE")
        self.call("one", None)
        self.hook("Stop", turn_id="turn", last_assistant_message="PRIVATE")
        result = self.audit({"data": [self.item("one")]})
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["resolved_post_unknown"], {})
        self.assertEqual(result["native_terminal_without_post"], {"missing_post_unknown": 1})
        self.assertFalse(self.r.db.execute("SELECT 1 FROM events WHERE type='PostToolUse'").fetchone())

    def test_unmatched_directories_are_diagnostics_never_a_fallback_join_or_project_gate(self):
        self.hook("UserPromptSubmit", turn_id="turn", prompt="PRIVATE")
        self.call("same")
        self.call("sibling")
        self.call("no-post", None)
        self.hook("Stop", turn_id="turn", last_assistant_message="PRIVATE")
        def at(key, cwd):
            entry = self.item(key)
            entry["item"]["cwd"] = cwd
            return entry
        outside = str(self.workspace.parent / "PRIVATE-sibling")
        result = self.audit({"data": [
            self.item("same"), at("sibling", outside), at("external", outside),
            at("local", str(self.workspace / "PRIVATE-nested")), at("absent", None),
            at("relative", "PRIVATE"), at("parent", str(self.workspace / ".." / "PRIVATE"))]})
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["resolved_post_unknown"], {"succeeded": 2})
        self.assertEqual(result["without_native"], 1)
        self.assertEqual(result["without_native_by_hook"], {"missing_post_unknown": 1})
        self.assertEqual(result["unmatched_native"], 5)
        self.assertEqual(result["unmatched_native_by_cwd"],
                         {"outside_thread_workspace": 1, "thread_workspace": 1, "unknown": 3})
        self.assertEqual(result["native_terminal_without_post"], {})

    def test_wrong_turn_agent_foreign_tool_and_stale_epoch_cannot_be_joined(self):
        self.call("ok")
        self.call("other", turn="different")
        self.call("mcp", name="mcp__PRIVATE")
        self.hook("SubagentStart", agent_id="child")
        self.call("child", agent_id="child")
        self.call("stale")
        self.r.db.execute("UPDATE operations SET host_epoch=host_epoch+1 WHERE id=?", (digest(["chat", "stale"]),))
        result = self.audit({"data": [self.item(x) for x in ("ok", "other", "mcp", "child", "stale")]})
        self.assertEqual(result["resolved_post_unknown"], {"succeeded": 1})
        self.assertEqual(result["unmatched_native"], 4)
        with self.assertRaises(ContractError):
            self.audit({"data": [self.item("ok", turn="other")]})
        with self.assertRaises(ContractError):
            self.audit({"data": []}, thread={"cwd": str(self.workspace.parent), "id": "chat"})
        with self.assertRaises(ContractError):
            self.audit({"data": []}, thread={"cwd": str(self.workspace), "id": "other"})

    def test_missing_malformed_declined_duplicate_or_contradictory_items_do_not_verify(self):
        for i in range(11):
            self.call(str(i))
        self.call("known", {"exit_code": 1})
        result = self.audit({"data": [self.item("0", False), self.item("1", "0"), self.item("2", None),
            self.item("3", 1, status="completed"), self.item("4", 0, status="failed"),
            self.item("5", status="declined"), self.item("6"), self.item("6", 1),
            self.item("7", status="inProgress"), self.item("8"), self.item("8"),
            self.item("9", kind="reasoning"), self.item("known")]})
        self.assertEqual(result["resolved_post_unknown"], {"succeeded": 1})
        self.assertEqual(result["by_native"]["ambiguous"], 1)
        self.assertEqual(result["without_native"], 2)
        self.assertEqual(result["disagreements"], 1)

    def test_skip_receipt_only_invalidated_conflict_and_mismatched_post(self):
        for key in ("ok", "minimal", "invalidated", "conflict", "mismatch"):
            self.call(key)
        for key, sql in (("minimal", "payload=json_set(payload,'$.receipt_only',1)"),
                         ("invalidated", "outcome='invalidated'"), ("mismatch", "task_revision=999")):
            self.r.db.execute("UPDATE events SET "+sql+" WHERE type='PostToolUse' AND operation=?",
                              (digest(["chat", key]),))
        self.r.db.execute("UPDATE operations SET conflict=1 WHERE id=?", (digest(["chat", "conflict"]),))
        keys = ("ok", "minimal", "invalidated", "conflict", "mismatch")
        result = self.audit({"data": [self.item(k) for k in keys]})
        self.assertEqual(result["resolved_post_unknown"], {"succeeded": 1})

    def test_post_from_another_turn_or_untyped_epoch_is_not_a_verified_pair(self):
        self.call("cmd")
        original = self.r.db.execute("SELECT payload FROM events WHERE type='PostToolUse'").fetchone()[0]
        for edit in ("'$.host_epoch',json('false')", "'$.turn_id','foreign'"):
            self.r.db.execute("UPDATE events SET payload=json_set(?," + edit + ") WHERE type='PostToolUse'",
                              (original,))
            result = self.audit({"data": [self.item("cmd")]})
            self.assertEqual(result["status"], "partial")
            self.assertEqual(result["resolved_post_unknown"], {})
            self.assertEqual(result["by_hook"], {"unlinked": 1})

    def test_event_limit_is_applied_before_filtering_not_after(self):
        self.call("old")
        self.call("recent")
        with patch.object(report, "_EVENT_LIMIT", 2):
            result = self.audit({"data": [self.item("old"), self.item("recent")]})
        self.assertEqual(result["resolved_post_unknown"], {"succeeded": 1})
        self.assertEqual(result["unmatched_native"], 1)
        self.assertEqual(result["status"], "partial")

    def test_only_the_operator_workspace_is_resolved_before_matching_the_thread(self):
        self.call("cmd")
        alias = self.workspace / ".." / self.workspace.name
        result = self.audit({"data": [self.item("cmd")]}, workspace=alias)
        self.assertEqual(result["resolved_post_unknown"], {"succeeded": 1})
        # A path supplied by the host must match without filesystem traversal.
        with self.assertRaisesRegex(ContractError, "exact local workspace"):
            self.audit(thread={"id": "chat", "cwd": str(alias)})

    def test_preflight_no_matching_project_turn_or_host_does_not_launch_codex(self):
        self.call("cmd")
        other = self.workspace.parent / "other"
        other.mkdir()
        self.r.project(other)
        with patch.object(report, "with_app_server") as launch:
            for folder, chat, turn in ((other, "chat", "turn"), (self.workspace, "unknown", "turn"),
                                       (self.workspace, "chat", "other"), (self.workspace, "chat", "")):
                with self.assertRaises(ContractError):
                    report.command_report(self.r.home, folder, chat, turn, "unused")
            launch.assert_not_called()
            with redirect_stderr(StringIO()):
                code = cli.main(["--home", str(self.r.home), "--workspace", str(self.workspace), "--host", "dsh",
                                 "codex-command-report", "--conversation", "chat", "--turn-id", "turn",
                                 "--codex-cli", "unused"])
            self.assertEqual(code, 1)
            launch.assert_not_called()

    def test_repeated_cursor_limits_and_unverified_nontext_response(self):
        self.call("unknown", {"stdout": "Exit code: 0"})
        self.call("other")
        first = {"data": [self.item("unknown")], "nextCursor": "same"}
        with self.assertRaises(ContractError):
            self.audit(first, first)
        with patch.object(items, "_MAX_PAGES", 1):
            result = self.audit(first)
        self.assertTrue(result["items_truncated"])
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["by_hook"]["nontext_post_unknown"], 1)
        self.assertEqual(result["without_native"], 1)
        self.assertEqual(result["resolved_post_unknown"], {})

    def test_changed_account_or_post_arriving_while_waiting(self):
        self.call("slow", None)
        def update(cli, cwd, consume):
            self.hook("PostToolUse", turn_id="turn", tool_name="Bash", tool_use_id="slow", tool_response="PRIVATE")
            return {digest(["chat", "slow"]): items.Command("succeeded", 500, 0, None)}, False
        with patch.object(report, "with_app_server", side_effect=update):
            result = report.command_report(self.r.home, self.workspace, "chat", "turn", "unused")
        self.assertEqual(result["resolved_post_unknown"], {"succeeded": 1})
        def changed(*args):
            self.r.scope_account_changed()
            return {}, False
        with patch.object(report, "with_app_server", side_effect=changed), self.assertRaises(ContractError):
            report.command_report(self.r.home, self.workspace, "chat", "turn", "unused")

    def test_missing_binary_or_workspace_executable_cannot_fall_back_to_path(self):
        self.call("cmd")
        executable = self.workspace / ("codex.exe" if os.name == "nt" else "codex")
        executable.touch()
        with patch.object(items.subprocess, "Popen") as launch:
            for binary in (str(executable), executable.name, str(self.workspace.parent / "different.exe")):
                with self.assertRaises(ContractError):
                    report.command_report(self.r.home, self.workspace, "chat", "turn", binary)
            launch.assert_not_called()

    def _stdio(self, reply):
        # Only this synthetic Python child may run. The real Codex CLI, user
        # config, credentials and external project files are never requested.
        binary = self.workspace.parent / ("codex.exe" if os.name == "nt" else "codex")
        binary.touch()
        popen = subprocess.Popen
        def start(args, **kwargs):
            self.assertEqual(args, [str(binary.resolve()), "app-server", "--listen", "stdio://"])
            self.assertFalse(any(k.startswith("ALP_") for k in kwargs["env"]))
            return popen([sys.executable, "-I", "-B", "-u", "-c", reply], **kwargs)
        output, errors = StringIO(), StringIO()
        with patch.object(items.subprocess, "Popen", side_effect=start), redirect_stdout(output), redirect_stderr(errors):
            status = cli.main(["--home", str(self.r.home), "--workspace", str(self.workspace),
                               "codex-command-report", "--conversation", "chat", "--turn-id", "turn",
                               "--codex-cli", str(binary)])
        self.assertNotIn("PRIVATE", output.getvalue() + errors.getvalue())
        return status, json.loads((errors if status else output).getvalue())

    def test_cli_real_stdio_reads_no_unrequested_turns(self):
        self.call("cmd")
        script = f"""import json, sys
for method in ('initialize','initialized','thread/read','thread/items/list'):
    request = json.loads(input())
    assert request['method'] == method
    if method == 'initialized':
        continue
    result = {{}}
    if method == 'thread/read':
        assert request['params'] == {{'includeTurns':False,'threadId':'chat'}}
        result = {{'thread': {{'cwd': {str(self.workspace)!r}, 'id': 'chat'}}}}
    if method == 'thread/items/list':
        assert request['params']['turnId'] == 'turn'
        result = {{'data': [{self.item("cmd", 1)!r}]}}
    print(json.dumps({{'method': 'notice', 'params': 'PRIVATE'}}))
    print(json.dumps({{'id':request['id'], 'result':result}}))
"""
        status, result = self._stdio(script)
        self.assertEqual(status, 0, result)
        self.assertEqual(result["resolved_post_unknown"], {"failed": 1})
        self.assertTrue(result["read_only"])

    def test_protocol_failures_are_bounded_private_and_do_not_fall_back(self):
        self.call("cmd")
        for line in ('{"id": 1, "error":{"message":"PRIVATE"}}', '{"id": 2, "result":{"PRIVATE":1}}',
                     '{"id": 1, "method":"PRIVATE"}', "PRIVATE", "PRIVATE"*200):
            with self.subTest(line=line[:12]), patch.object(items, "_MAX_LINE", 256):
                status, result = self._stdio(f"input();print({line!r})")
                self.assertEqual((status, result["status"]), (1, "error"))
        with patch.object(items, "_TIMEOUT", 0.5):
            status, result = self._stdio("input();input()")
            self.assertEqual(status, 1)
            self.assertIn("timed out", result["reason"])
