"""Codex MCP writes and native callbacks have separate completion boundaries."""
import unittest
from unittest.mock import patch

from agent_learning.runtime import ContractError, digest
from tests import test_phase_review_boundaries as fixtures


class TaskSwitchReceiptTests(unittest.TestCase):
    fixture = fixtures.PhaseStopTurnBoundaryTests
    runtime, host_events = fixture.runtime, fixture.host_events
    _connect, _task = fixture._connect, fixture._task
    _hook, _prompt = fixture._hook, fixture._prompt
    _handle = staticmethod(fixture._handle)

    def setUp(self):
        self.fixture.setUp(self)
        self._connect()
        self._task(self._prompt(1, "first stage"), "first stage", status="delivered")
        self.send("stop", turn=1, text="First stage finished")
        handle = self._prompt(2, "继续推进")
        self.old = self.r.task(self.p, self.conversation)
        self.args = dict(context_handle=handle, goal="check mapping of constraints", status="active",
                         new_task=True, scope={"mode": "analysis"}, expected_task_id=self.old["id"],
                         expected_write_version=self.old["write_version"])
        self.pre = dict(turn_id="2", tool_use_id="switch", tool_name="mcp__agent_learning__task_update",
                        tool_input=self.args)

    def operation(self, key="switch"):
        return self.r.db.execute("SELECT * FROM operations WHERE project=? AND id=?",
                                 (self.p, digest([self.conversation, key]))).fetchone()

    def progress(self, **changes):
        self._hook("PreToolUse", **{"turn_id": "2", "tool_use_id": "next", "tool_name": "Bash",
                                    "tool_input": {"command": "echo check"}, **changes})

    def switch(self):
        self._hook("PreToolUse", **self.pre)
        return self.server.call("task_update", self.args)

    def test_missing_post_after_same_turn_progress_and_late_native_receipt(self):
        new = self.switch()
        self.assertEqual(self.operation()["state"], "started")
        self.progress()
        op = self.operation()
        self.assertEqual((op["state"], op["observation"], op["conflict"]), ("unknown", "unknown", 0))
        self.assertEqual(self.operation("next")["task_id"], new["id"])
        self.assertEqual(self.operation("next")["state"], "started")
        self.assertEqual(self.r.db.execute("SELECT type FROM events WHERE operation=?", (op["id"],)).fetchone()[0],
                         "PreToolUse")
        from agent_learning.quality_report import _tool_receipts
        self.assertEqual(_tool_receipts(self.r.db, self.p, 0, 3000000000)["by_status"],
                         {"missing_post_unknown": 1, "awaiting_post": 1})
        self.assertFalse(self.r.db.execute("SELECT 1 FROM events WHERE type='PostToolUse'").fetchone())
        self.assertFalse(self.r.db.execute("SELECT 1 FROM admin_calls").fetchone())
        for _ in range(2):
            self._hook("PostToolUse", **self.pre, tool_response={"isError": False})
        op = self.operation()
        self.assertEqual((op["state"], op["observation"], op["task_id"], op["task_write_version"]),
                         ("call_completed", "call_completed", self.old["id"], self.old["write_version"]))
        self.assertEqual(self.r.db.execute("SELECT count(*) FROM events WHERE type='PostToolUse'").fetchone()[0], 1)

    def test_native_post_before_next_call_is_authoritative(self):
        self.switch()
        self._hook("PostToolUse", **self.pre, tool_response={"isError": True})
        self.progress()
        self.assertEqual(self.operation()["state"], "failed")

    def test_ambiguous_parallel_identical_updates_stay_pending(self):
        self._hook("PreToolUse", **{**self.pre, "tool_use_id": "other"})
        self.switch()
        self.progress()
        self.assertEqual([self.operation(key)["state"] for key in ("switch", "other")], ["started"] * 2)

    def test_other_request_with_same_version_is_not_the_missing_call(self):
        self._hook("PreToolUse", **self.pre)
        self.server.call("task_update", {**self.args, "scope": {}})
        self.progress()
        self.assertEqual(self.operation()["state"], "started")

    def test_stale_write_does_not_retire_pre(self):
        self._hook("PreToolUse", **self.pre)
        with self.assertRaises(ContractError):
            self.server.call("task_update", {**self.args, "expected_write_version": 0})
        self.progress()
        self.assertEqual(self.operation()["state"], "started")

    def test_unrelated_turn_cannot_resolve_pre(self):
        self.switch()
        self.progress(turn_id="different")
        self.assertEqual(self.operation()["state"], "started")

    def test_child_progress_cannot_resolve_parent(self):
        self.switch()
        self.progress(agent_id="child")
        self.assertEqual(self.operation()["state"], "started")

    def test_retired_pre_cannot_be_used_as_a_witness(self):
        self.switch()
        self.r.db.execute("UPDATE events SET outcome='invalidated' WHERE id=?", (self.operation()["last_event"],))
        self.progress()
        self.assertEqual(self.operation()["state"], "started")

    def test_non_mcp_write_with_same_arguments_is_not_a_witness(self):
        self._hook("PreToolUse", **self.pre)
        self.r.task_update(self.p, self.conversation, **self.args)
        self.progress()
        self.assertEqual(self.operation()["state"], "started")

    def test_optional_link_cannot_displace_small_task_event(self):
        import json
        self.r.config["event_max_chars"] = 160
        new = self.switch()
        payload = self.r.db.execute("SELECT payload FROM events WHERE type='TaskUpdate' AND task_id=?",
                                    (new["id"],)).fetchone()[0]
        fields = json.loads(payload)
        self.assertNotIn("switch_pre_event", fields)
        self.assertNotIn("truncated", fields)
        self.assertEqual(fields["write_version"], new["write_version"])
        self.assertEqual(fields["goal"], new["goal"])

    def test_same_clock_and_no_phase_events(self):
        from agent_learning.phase_review import configure
        configure(self.r, self.p, {"mode": "legacy"}, 1)
        with patch("time.time", return_value=3000000000.0):
            self.switch()
            self.progress()
        self.assertEqual(self.operation()["state"], "unknown")
