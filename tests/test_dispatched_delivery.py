"""Codex cross-chat handoffs, isolated real hooks and MCP writes, no model calls."""
import sqlite3
import unittest
from unittest.mock import patch

from agent_learning.phase_dispatched import verify_delivery
from tests import test_phase_review_boundaries as fixtures


class DispatchedDeliveryTests(unittest.TestCase):
    fixture = fixtures.PhaseStopTurnBoundaryTests
    setUp = fixture.setUp
    runtime, host_events = fixture.runtime, fixture.host_events
    _connect, _deliver, _task = fixture._connect, fixture._deliver, fixture._task
    _hook, _prompt, _receipts = fixture._hook, fixture._prompt, fixture._receipts
    _handle = staticmethod(fixture._handle)

    def _start(self):
        self._connect()
        first = self._deliver(10, "Archive the first convention")
        self.send("stop", turn=10, text="First convention documented")
        self.assertEqual(self._receipts()[first["id"]]["state"], "sealed")
        self.handle = self.r.register_context(self.p, self.conversation)["context_handle"]

    def test_mid_turn_reload_recovers_existing_parent_once_before_dispatch(self):
        self._start()
        from agent_learning.mcp import Server
        self.server = Server(self.r, self.p, workspace=self.workspace)
        task = self.r.task(self.p, self.conversation)
        def tool(key, **overrides):
            return self._hook("PreToolUse", tool_name="Bash", tool_use_id=key, turn_id="20",
                              tool_input={}, **overrides)
        self.assertNotIn(self.handle, str(tool("child", agent_id="worker")))
        self.assertEqual(self._handle(tool("first")), self.handle)
        self.assertNotIn(self.handle, str(tool("second")))
        self.assertEqual(task, self.r.task(self.p, self.conversation))
        self.assertTrue(self.server.call("session_context", {"context_handle": self.handle})["context_bound"])
        delivered = self._dispatch(20)
        self.send("stop", turn=20, text="Bounded evidence after a mid-turn reconnect")
        self.assertEqual(self._receipts()[delivered["id"]]["state"], "queued")
        self.assertEqual(self.r.db.execute("SELECT COUNT(*) FROM events WHERE type='UserPromptSubmit'").fetchone()[0], 1)
        self.assertEqual(self.r.db.execute("SELECT COUNT(*) FROM admin_calls").fetchone()[0], 0)

    def _dispatch(self, turn=20, *, pre=True, post=True, pre_input=None, **override):
        goal = f"Complete convention for a dispatched task {turn}"
        active = self._task(self.handle, goal, new_task=True)
        args = {"context_handle": self.handle, "goal": goal, "status": "delivered",
                "expected_task_id": active["id"], "expected_write_version": active["write_version"]}
        hook = {"turn_id": str(turn), "tool_use_id": "op-" + active["id"],
                "tool_name": "mcp__agent_learning__task_update", "tool_input": {**args, **(pre_input or {})}}
        if pre:
            self._hook("PreToolUse", **hook)
        delivered = self.server.call("task_update", args)
        if post:
            self._hook("PostToolUse", **{**hook, "tool_response": {"isError": False}, **override})
        return delivered

    def _phase(self, task):
        return self.r.db.execute("SELECT * FROM review_phases WHERE project=? AND task_id=?",
                                 (self.p, task["id"])).fetchone()

    def test_dispatched_parent_requires_exact_completed_write_and_stop(self):
        self._start()
        task = self._dispatch()
        self.send("stop", turn=20, child=True)
        self.send("stop", turn=10, text="Earlier reply projected with a different length")
        self.send("stop", turn=21, text="Different turn")
        self.assertEqual(self._phase(task)["state"], "awaiting_stop")
        self.send("stop", turn=20, text="A sourced convention for the second release")
        receipt = self._receipts()[task["id"]]
        self.assertEqual((receipt["state"], receipt["turn_id"], receipt["event_task"],
                          receipt["task_write_version"]), ("queued", "20", task["id"], task["write_version"]))
        self.assertEqual(self.r.db.execute("SELECT COUNT(*) FROM events WHERE type='UserPromptSubmit'").fetchone()[0], 1)
        self.assertEqual(self.r.db.execute("SELECT COUNT(*) FROM phase_review_batches").fetchone()[0], 1)
        self.send("stop", turn=20, text="A sourced convention for the second release")
        self.send("stop", turn=20, text="Another projection after completion")
        self.assertEqual(self._receipts()[task["id"]], receipt)
        self.assertEqual(self.send("prompt", turn=20, text="Late prompt for this dispatch"), {})
        next_task = self._dispatch(30)
        self.send("stop", turn=20)
        self.assertEqual(self._phase(next_task)["state"], "awaiting_stop")
        self.send("stop", turn=30)
        self.assertEqual(self._phase(next_task)["state"], "sealed")
        self.assertEqual(self.r.db.execute("SELECT COUNT(*) FROM admin_calls").fetchone()[0], 0)

    def test_missing_ambiguous_or_untrusted_evidence_is_not_a_witness(self):
        self._start()
        cases = [{"pre": False}, {"post": False}, {"tool_name": "other__task_update"},
                 {"turn_id": "unrelated"}, {"tool_use_id": "another-operation"},
                 {"tool_response": {"isError": True}}, {"tool_response": {}},
                 {"pre_input": {"expected_task_id": "not-this-task"}},
                 {"pre_input": {"expected_write_version": 0}},
                 {"pre_input": {"status": "active"}}, {"agent_id": "child"}]
        for turn, values in enumerate(cases, 21):
            with self.subTest(turn=turn):
                task = self._dispatch(turn, **values)
                self.send("stop", turn=turn, text="A public answer cannot replace a missing receipt")
                self.assertEqual(self._phase(task)["state"], "awaiting_stop")
        task = self._dispatch(10)
        self.send("stop", turn=10, text="A closed turn is not a new dispatch")
        self.assertEqual(self._phase(task)["state"], "awaiting_stop")
        self.assertEqual(self.r.db.execute("SELECT COUNT(*) FROM phase_review_batches").fetchone()[0], 0)

    def test_other_task_replayed_operation_or_invalidated_input_cannot_close(self):
        self._start()
        first = self._dispatch()
        second = self._dispatch(21)
        self.send("stop", turn=20)
        self.assertEqual(self._phase(first)["state"], "awaiting_stop")
        self.assertEqual(self._phase(second)["state"], "awaiting_stop")
        self.r.db.execute("UPDATE events SET outcome='invalidated' WHERE type='PreToolUse' AND task_id=?",
                          (second["id"],))
        self.send("stop", turn=21)
        self.assertEqual(self._phase(second)["state"], "awaiting_stop")
        third = self._dispatch(22)
        self.r.db.execute("UPDATE operations SET conflict=1 WHERE task_id=?", (third["id"],))
        self.send("stop", turn=22)
        self.assertEqual(self._phase(third)["state"], "awaiting_stop")

    def test_competing_update_or_new_turn_stays_unbound(self):
        self._start()
        original = self._hook
        def overlapping(kind, **hook):
            if kind == "PreToolUse":
                original(kind, **{**hook, "tool_use_id": "competing", "turn_id": "19"})
            return original(kind, **hook)
        with patch.object(self, "_hook", side_effect=overlapping):
            task = self._dispatch()
        self.send("stop", turn=20)
        self.assertEqual(self._phase(task)["state"], "awaiting_stop")

        task = self._dispatch(30)
        self._hook("PreToolUse", turn_id="31", tool_use_id="new-turn", tool_name="read_file")
        self.send("stop", turn=30)
        self.assertEqual(self._phase(task)["state"], "awaiting_stop")
        self.assertEqual(self.r.db.execute("SELECT state FROM operations WHERE task_id=? AND tool_name='read_file'",
                                          (task["id"],)).fetchone()[0], "started")

    def test_same_turn_handoff_and_equal_wall_clock_are_supported(self):
        self._start()
        with patch("time.time", return_value=3000000000.0):
            task = self._dispatch()
            self._hook("PreToolUse", turn_id="20", tool_use_id="handoff", tool_name="send_message_to_thread")
            self._hook("PostToolUse", turn_id="20", tool_use_id="handoff", tool_name="send_message_to_thread",
                       tool_response={"isError": False})
            self.send("stop", turn=20)
        self.assertIsNotNone(self._phase(task)["event_id"])

    def test_missing_public_stop_does_not_create_a_dispatched_receipt(self):
        self._start()
        task = self._dispatch()
        self._hook("Stop", turn_id="20")
        self.assertIsNone(self._phase(task)["event_id"])
        self.send("stop", turn=20)
        self.assertIsNone(self._phase(task)["event_id"], "Do not attach a replacement Stop by guessing.")

    def test_missing_witness_lookup_preserves_unbound_stop(self):
        self._start()
        task = self._dispatch()
        with patch("agent_learning.phase_dispatched.verify_delivery", side_effect=sqlite3.OperationalError()):
            self.send("stop", turn=20)
        self.assertIsNone(self._phase(task)["event_id"])
        self.assertEqual(self.r.db.execute("SELECT COUNT(*) FROM events WHERE type='Stop' AND task_id IS NULL "
                                           "AND json_extract(payload,'$.turn_id')='20'").fetchone()[0], 1)

    def test_historical_witness_ends_at_original_stop_without_writes(self):
        self._start()
        with patch("agent_learning.phase_turns._dispatched_stop", return_value=(False, None)):
            task = self._dispatch()
            self.send("stop", turn=20)
            self._dispatch(21)
            self.send("stop", turn=21)
        phase = self._phase(task)
        stops = self.r.db.execute("SELECT id FROM events WHERE type='Stop' AND task_id IS NULL ORDER BY rowid").fetchall()
        before = self.r.db.total_changes
        self.assertTrue(verify_delivery(self.r.db, phase, "20", stop_id=stops[0][0]))
        self.assertIsNone(verify_delivery(self.r.db, phase, "20", stop_id=stops[1][0]))
        self.assertIsNone(verify_delivery(self.r.db, phase, "21", stop_id=stops[1][0]))
        self.assertIsNone(verify_delivery(self.r.db, phase, "20"))
        for bad in ({"host_scope": "dsh:default"}, {"session_epoch": 99}, {"governance_epoch": 99},
                    {"task_revision": 999}):
            self.assertIsNone(verify_delivery(self.r.db, {**phase, **bad}, "20", stop_id=stops[0][0]))
        self.assertEqual(self.r.db.total_changes, before)
