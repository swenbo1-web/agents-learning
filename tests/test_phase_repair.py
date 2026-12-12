"""Recovery is operator-only. Use the real isolated dispatch sequence."""
import contextlib
import io
import json
import unittest
from unittest.mock import patch

from agent_learning.cli import main
from agent_learning.phase_repair import preview, repair
from agent_learning.runtime import ContractError
from tests import test_dispatched_delivery as dispatched


class PhaseRepairTests(unittest.TestCase):
    fixture = dispatched.DispatchedDeliveryTests
    runtime, host_events = fixture.runtime, fixture.host_events
    _connect, _deliver, _task = fixture._connect, fixture._deliver, fixture._task
    _hook, _prompt, _receipts = fixture._hook, fixture._prompt, fixture._receipts
    _handle = staticmethod(fixture._handle)
    _dispatch, _phase, _start = fixture._dispatch, fixture._phase, fixture._start

    def setUp(self):
        self.fixture.setUp(self)
        self._start()
        with patch("agent_learning.phase_turns._dispatched_stop", return_value=(False, None)):
            self.first = self._dispatch(20)
            self.send("stop", turn=20, text="Original confidential handoff")
            self.second = self._dispatch(30)
            self.send("stop", turn=30, text="Another handoff")
        self.phase_id = self._phase(self.first)["id"]
        self.args = ["--home", str(self.r.home), "--workspace", str(self.workspace)]

    def plan(self):
        return preview(self.r, self.p, phase_id=self.phase_id)["items"][0]

    def apply(self, plan):
        return repair(self.r, self.workspace, self.p, self.phase_id, plan["plan_id"], confirm=True)

    def test_repair_seals_original_delivery_only_and_preserves_event_and_current_task(self):
        db = self.r.db
        query = "SELECT id,payload,capture_digest,created,business_digest FROM events WHERE type='Stop' ORDER BY rowid"
        before = db.execute(query).fetchall()
        task = self.r.task(self.p, self.conversation)
        writes = db.total_changes
        plan = self.plan()
        self.assertTrue(plan["eligible"])
        self.assertEqual(db.total_changes, writes)
        self.assertNotIn("confidential", json.dumps(plan))
        with patch("agent_learning.phase_review.prepare", side_effect=AssertionError("no scheduling")), \
             patch("subprocess.Popen", side_effect=AssertionError("no models")):
            self.assertEqual(self.apply(plan)["status"], "sealed")
        self.assertEqual(before, db.execute(query).fetchall())
        self.assertEqual(self.r.task(self.p, self.conversation), task)
        self.assertEqual(self._phase(self.first)["event_id"], before[1]["id"])
        self.assertEqual(self._phase(self.second)["state"], "awaiting_stop")
        self.assertEqual(db.execute("SELECT COUNT(*) FROM admin_calls").fetchone()[0], 0)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM events WHERE type='PhaseReceiptRepaired'").fetchone()[0], 1)
        with self.assertRaises(ContractError):
            self.apply(plan)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM events WHERE type='PhaseReceiptRepaired'").fetchone()[0], 1)

    def test_stale_or_invalidated_receipt_and_cross_project_rejected(self):
        plan = self.plan()
        with self.assertRaises(ContractError):
            repair(self.r, self.workspace, "another-project", self.phase_id, plan["plan_id"], confirm=True)
        with self.assertRaises(ContractError):
            self.apply(dict(plan, plan_id="stale"))
        self.r.db.execute("UPDATE events SET outcome='invalidated' WHERE type='Stop' AND task_id IS NULL")
        self.assertFalse(self.plan()["eligible"])
        with self.assertRaises(ContractError):
            self.apply(plan)

    def test_failed_seal_rolls_back_claim(self):
        plan = self.plan()
        for claimed in (False, True):
            with patch("agent_learning.phase_repair.seal_phase", return_value=claimed), self.assertRaises(ContractError):
                self.apply(plan)
            self.assertEqual(self.plan(), plan)
        self.assertEqual(self.r.db.execute(
            "SELECT COUNT(*) FROM events WHERE type='Stop' AND task_id IS NULL").fetchone()[0], 2)

    def test_prior_closed_prompt_and_lost_candidate_exposure_cannot_be_reattached(self):
        from agent_learning.runtime import digest
        plan = self.plan()
        self.r.db.execute("UPDATE phase_root_turns SET recent_turn_keys=?", (json.dumps([digest("20")]),))
        self.assertFalse(self.plan()["eligible"])
        self.r.db.execute("UPDATE phase_root_turns SET recent_turn_keys='[]'")
        self.assertTrue(self.plan()["eligible"])
        self.r.db.execute("INSERT INTO candidate_reference_exposures(project,conversation,agent,host_epoch,"
                          "candidate_id,reference_version,body_digest,updated) VALUES(?,?,'',?,'x','v','d',?)",
                          (self.p, self.conversation, self.r.session_epoch(), plan["stop_time"] + 5))
        self.assertFalse(self.plan()["eligible"])
        with self.assertRaises(ContractError):
            self.apply(plan)

    def test_cli_preflight_and_confirm(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), patch("agent_learning.phase_repair.Runtime.__init__",
                                                   side_effect=AssertionError("no initialization")):
            self.assertEqual(main(self.args + ["phase-recovery-plan", "--conversation", self.native]), 0)
        result = json.loads(out.getvalue())
        self.assertEqual(result["eligible"], 2)
        self.assertNotIn("confidential", out.getvalue())
        args = self.args + ["phase-recovery-apply", "--phase-id", self.phase_id, "--plan-id", self.plan()["plan_id"]]
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main(args), 1)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(args + ["--confirm"]), 0)
        self.assertEqual(self._phase(self.first)["state"], "sealed")

    def test_epoch_change_does_not_adopt_historical_data(self):
        plan = self.plan()
        self.r.db.execute("UPDATE host_state SET epoch=epoch+1")
        self.assertEqual(preview(self.r, self.p)["items"], [])
        with self.assertRaises(ContractError):
            self.apply(plan)

    def test_panel_distinguishes_a_stop_with_no_task_from_an_absent_stop(self):
        from agent_learning.phase_boundary_diagnostics import delivery_boundary_diagnostics
        before = self.r.db.total_changes
        report = delivery_boundary_diagnostics(self.r, self.p)
        self.assertEqual(report["counts"], {"unassigned_stop": 2})
        self.assertTrue(all(i["stop_observed"] is None for i in report["items"]))
        self.assertNotIn("confidential", json.dumps(report))
        self.assertEqual(self.r.db.total_changes, before)

    def test_old_child_warning_is_explicit_and_keeps_original_task(self):
        r, p, c = self.r, self.p, self.conversation
        child = r.register_context(p, c, "worker")["context_handle"]
        self.assertNotIn("notice", r.session_context(p, child)["assignment"])
        parent = self._task(self.handle, "Start another contract", new_task=True)
        info = r.session_context(p, child)
        self.assertEqual(info["assignment"]["notice"], "assignment_stale")
        self.assertEqual(info["task"]["id"], self.second["id"])
        self.assertEqual(info["parent_task"]["id"], parent["id"])
        self.assertEqual(info["task_access"], "parent_read_only")
