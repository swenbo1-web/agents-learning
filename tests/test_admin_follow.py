"""Source-model choices use sealed stages and synthetic reviewers only."""
import json
import subprocess
import unittest
from unittest.mock import patch

from agent_learning.admin import admin_once
from agent_learning.admin_control import apply_control, control_summary
from agent_learning.admin_lifecycle import retry_call
from agent_learning.phase_review import packet, prepare
from agent_learning.runtime import ContractError
from tests import test_admin_control as control, test_phase_review as stages
from tests.test_module6_queue import fake_reviewer


class ModelChoiceTests(unittest.TestCase):
    setUp = control.AdminControlTests.setUp
    body = control.AdminControlTests.body

    def test_compare_last_attempt_to_same_root_and_save_without_dispatch(self):
        apply_control(self.r, self.p, self.body())
        self.r.admin_observe_model(self.p, "root-chat", "new-root-model")
        self.r.admin_observe_model(self.p, "other", "other-chat-model")
        with patch("agent_learning.admin.subprocess.Popen", fake_reviewer("skip")):
            self.assertEqual(admin_once(self.r, self.p)["status"], "skip")
        before = self.r.db.total_changes
        view = control_summary(self.r, self.p, include_health=False)
        comparison = view["routing"]["model_comparison"]
        self.assertEqual(comparison["source_model"], "new-root-model")
        self.assertEqual(comparison["review_model"], "observed-model-v1")
        self.assertTrue(comparison["different"])
        self.assertFalse(comparison["failed"])
        self.assertNotIn("root-chat", json.dumps(comparison))
        self.assertEqual(before, self.r.db.total_changes)
        with patch("agent_learning.admin.subprocess.Popen") as launch:
            settled = apply_control(self.r, self.p, self.body(model_mode="current", request_id="follow"))
            self.assertEqual(settled["launch"]["status"], "not_requested")
            self.assertEqual(self.r.resolve_admin_executor(self.p, "root-chat")["model"], "new-root-model")
            self.assertEqual(self.r.resolve_admin_executor(self.p, "other")["model"], "other-chat-model")
            self.r.admin_observe_model(self.p, "root-chat", "third-model")
            self.assertEqual(self.r.resolve_admin_executor(self.p, "root-chat")["model"], "third-model")
            self.assertEqual(self.r.admin_first_model_binding(self.p)["model"], "observed-model-v1")
            self.r.admin_observe_model(self.p, "root-chat", active=False)
            self.assertNotIn("model_comparison", control_summary(self.r, self.p)["routing"])
            launch.assert_not_called()


class StageModelTests(unittest.TestCase):
    setUp = stages.PhaseReviewTests.setUp
    phase = stages.PhaseReviewTests.phase

    def combined(self, mode="current"):
        self.r.admin_configure(self.p, True, model_mode=mode)
        for source in ("one", "two"):
            self.r.admin_observe_model(self.p, source, "same-model")
            self.phase(source, "Separate contract " + source)
        row = self.r.db.execute("SELECT problem_id,packet FROM phase_review_batches WHERE state='pending'").fetchone()
        self.assertEqual(len(json.loads(row[1])["phase_ids"]), 2)
        other = ({"one", "two"} - {json.loads(row[1])["executor_conversation"]}).pop()
        return row[0], other

    def test_unlaunched_batch_regroups_if_nonrepresentative_root_switches(self):
        old, other = self.combined()
        self.r.admin_observe_model(self.p, other, "different-model")
        with self.assertRaisesRegex(ContractError, "source model"):
            packet(self.r, self.p, old)
        with patch("agent_learning.admin.subprocess.Popen") as launch:
            admin_once(self.r, self.p)
            launch.assert_not_called()
        self.assertEqual(self.r.db.execute("SELECT state FROM phase_review_batches WHERE problem_id=?", (old,)).fetchone()[0], "stale")
        self.assertEqual(self.r.db.execute("SELECT COUNT(*) FROM review_phases WHERE state='sealed'").fetchone()[0], 2)
        self.r.admin_observe_model(self.p, "third", "different-model")
        self.phase("third", "Third independent convention")
        with patch("agent_learning.admin.subprocess.Popen", stages.reviewer("skip")):
            self.assertEqual(admin_once(self.r, self.p)["status"], "skip")
        plans = self.r.db.execute("SELECT body FROM admin_execution_plans").fetchall()
        self.assertEqual([json.loads(row[0])["model"] for row in plans], ["different-model"])

    def test_missing_root_when_changing_from_first_is_not_filled_from_another_chat(self):
        old, other = self.combined("first")
        self.r.admin_observe_model(self.p, other, active=False)
        self.assertIsNotNone(packet(self.r, self.p, old))
        self.r.admin_configure(self.p, True, model_mode="current")
        with self.r.transaction():
            prepare(self.r, self.p)
        self.assertEqual(self.r.db.execute("SELECT state FROM phase_review_batches WHERE problem_id=?", (old,)).fetchone()[0], "stale")
        self.assertEqual(self.r.db.execute("SELECT COUNT(*) FROM admin_calls").fetchone()[0], 0)

    def test_unrelated_chat_and_child_do_not_split_a_valid_batch(self):
        old, other = self.combined()
        self.r.admin_observe_model(self.p, "unrelated", "different-model")
        self.r.admin_observe_model(self.p, other, "child", agent_id="side-task")
        self.assertIsNotNone(packet(self.r, self.p, old))
        with patch("agent_learning.admin.subprocess.Popen", stages.reviewer("skip")):
            self.assertEqual(admin_once(self.r, self.p)["status"], "skip")

    def test_model_divergence_during_startup_blocks_the_first_input(self):
        _, other = self.combined()

        def start(*args, **kwargs):
            process = stages.reviewer()(*args, **kwargs)
            self.r.admin_observe_model(self.p, other, "changed-at-start")
            return process

        with patch("agent_learning.admin.subprocess.Popen", side_effect=start):
            result = admin_once(self.r, self.p)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["usage"]["execution"]["reason_code"], "review_context_changed")
        self.assertFalse(result["usage"]["execution"]["input_submission_attempted"])
        self.assertEqual(self.r.db.execute("SELECT COUNT(*) FROM candidates").fetchone()[0], 0)

    def test_late_model_divergence_does_not_publish_or_resubmit_the_response(self):
        _, other = self.combined()

        def change(_packet):
            self.r.admin_observe_model(self.p, other, "changed-during-review")

        with patch("agent_learning.admin.subprocess.Popen", stages.reviewer(callback=change)):
            result = admin_once(self.r, self.p)
        self.assertEqual(result["status"], "failed")
        self.assertTrue(result["usage"]["execution"]["input_submission_attempted"])
        self.assertEqual(self.r.db.execute("SELECT COUNT(*) FROM candidates").fetchone()[0], 0)
        with patch("agent_learning.admin.subprocess.Popen") as launch:
            admin_once(self.r, self.p)
            launch.assert_not_called()
        self.assertEqual(self.r.db.execute("SELECT COUNT(*) FROM admin_calls").fetchone()[0], 1)

    def test_failed_first_model_stays_protected_and_new_work_uses_new_model(self):
        old, _ = self.combined("first")
        for source in ("one", "two"):
            self.r.admin_observe_model(self.p, source, "new-model")

        class Refused(stages.reviewer()):
            def communicate(self, *args, **kwargs):
                self.returncode = 1
                return None, None

        with patch("agent_learning.admin.subprocess.Popen", Refused):
            result = admin_once(self.r, self.p)
        self.assertEqual(result["status"], "failed", result)
        comparison = control_summary(self.r, self.p)["routing"]["model_comparison"]
        self.assertTrue(comparison["different"] and comparison["failed"])
        self.r.admin_configure(self.p, True, model_mode="current")
        with patch("agent_learning.admin.subprocess.Popen") as launch:
            admin_once(self.r, self.p)
            launch.assert_not_called()
        for source in ("new-one", "new-two"):
            self.r.admin_observe_model(self.p, source, "new-model")
            self.phase(source, "Fresh source " + source)
        with patch("agent_learning.admin.subprocess.Popen", stages.reviewer("skip")):
            self.assertEqual(admin_once(self.r, self.p)["status"], "skip")
        calls = self.r.db.execute("SELECT a.problem,a.state,a.retry_allowed,json_extract(e.body,'$.model') "
            "FROM admin_calls a JOIN admin_execution_plans e ON a.id=e.call_id ORDER BY a.created").fetchall()
        self.assertEqual(len(calls), 2)
        self.assertEqual(tuple(calls[0]), (old, "failed", 0, "same-model"))
        self.assertNotEqual(calls[1][0], old)
        self.assertEqual(calls[1][3], "new-model")

    def test_explicit_retry_of_unknown_result_never_splits_into_multiple_calls(self):
        old, other = self.combined()

        class Timeout(stages.reviewer()):
            def communicate(self, *args, **kwargs):
                raise subprocess.TimeoutExpired("simulated", 5)

        with patch("agent_learning.admin.subprocess.Popen", Timeout):
            result = admin_once(self.r, self.p)
        self.assertEqual(result["status"], "timeout_unknown")
        self.r.admin_observe_model(self.p, other, "different-model")
        retry_call(self.r, self.p, result["call_id"], "explicit synthetic retry")
        with self.r.transaction():
            prepare(self.r, self.p, force=True)
        batches = self.r.db.execute("SELECT problem_id,state FROM phase_review_batches").fetchall()
        self.assertEqual([tuple(row) for row in batches], [(old, "executor_waiting")])
        self.assertEqual(self.r.db.execute("SELECT COUNT(*) FROM admin_calls").fetchone()[0], 1)
