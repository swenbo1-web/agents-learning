"""Freeze review authorization and case revisions through executor startup."""

import json
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from agent_learning.admin import admin_once
from agent_learning.admin_control import apply_control
from tests import test_admin_review_flow as review_fixtures
from tests import test_phase_review as phase_fixtures
from tests.test_module6_queue import fake_reviewer


def _startup_change(callback, reviewer):
    def start(*args, **kwargs):
        process = reviewer(*args, **kwargs)
        callback()
        return process
    return start


class AdminInputFenceTests(unittest.TestCase):
    setUp = review_fixtures.ReviewFlowTests.setUp
    control = review_fixtures.ReviewFlowTests.control
    history = review_fixtures.ReviewFlowTests.history

    def no_input(self, *_):
        self.fail("review input was delivered after its authorization or case changed")

    def assert_stale_start(self, case, change):
        with patch("agent_learning.admin.subprocess.Popen", side_effect=_startup_change(
                change, fake_reviewer(callback=self.no_input))) as start:
            result = admin_once(self.r, self.p, case["id"])
        start.assert_called_once()
        self.assertEqual(result["status"], "failed", result)
        execution = result["usage"]["execution"]
        self.assertEqual(execution["reason_code"], "review_context_changed")
        self.assertFalse(execution["input_submission_attempted"])
        self.assertEqual(self.r.db.execute("SELECT COUNT(*) FROM admin_executor_failures").fetchone()[0], 0)
        self.assertEqual(self.r.db.execute("SELECT COUNT(*) FROM candidates").fetchone()[0], 0)

    def test_operator_model_change_after_process_creation_blocks_input(self):
        case = self.r.feedback(self.p, "root", "Project convention", "project")

        def change():
            self.r.admin_configure(self.p, True, model_mode="fixed", model="new-review-model", expected_policy_version=0)

        self.assert_stale_start(case, change)

    def test_new_case_evidence_after_process_creation_blocks_input(self):
        case = self.r.feedback(self.p, "root", "Project convention", "project")

        def change():
            updated = self.r.feedback(self.p, "root", "Project convention", "project", resolution="New observation")
            self.assertEqual(updated["id"], case["id"])
            self.assertGreater(updated["revision"], case["revision"])

        self.assert_stale_start(case, change)

    def test_observed_model_change_after_process_creation_blocks_input(self):
        self.r.admin_configure(self.p, True, model_mode="current", expected_policy_version=0)
        case = self.r.feedback(self.p, "root", "Project convention", "project")
        self.assert_stale_start(case, lambda: self.r.admin_observe_model(self.p, "root", "new-observed-model"))

    def test_daily_pause_after_process_creation_blocks_unsubmitted_review(self):
        case = self.r.feedback(self.p, "root", "Project convention", "project")
        self.assert_stale_start(case, lambda: apply_control(self.r, self.p, self.control(enabled=False), details=False))

    def test_history_pause_after_process_creation_blocks_input(self):
        job_id = self.history()["job_id"]

        with patch("agent_learning.admin.subprocess.Popen", side_effect=_startup_change(
                lambda: self.r.history_pause(self.p, job_id), fake_reviewer(callback=self.no_input))) as start:
            self.r.history_run(self.p, job_id, allow_review=True, max_calls=1, max_seconds=60)
        start.assert_called_once()
        state, usage = self.r.db.execute("SELECT state,usage FROM admin_calls").fetchone()
        self.assertEqual(state, "failed")
        execution = json.loads(usage)["execution"]
        self.assertEqual(execution["reason_code"], "review_context_changed")
        self.assertFalse(execution["input_submission_attempted"])

    def test_daily_pause_does_not_block_separately_authorized_history_review(self):
        job_id = self.history()["job_id"]
        seen = []

        def pause_daily():
            apply_control(self.r, self.p, self.control(enabled=False), details=False)

        with patch("agent_learning.admin.subprocess.Popen", side_effect=_startup_change(
                pause_daily, fake_reviewer(callback=lambda packet, _: seen.append(packet["problem"]["id"])))):
            self.r.history_run(self.p, job_id, allow_review=True, max_calls=1, max_seconds=60)
        state, problem = self.r.db.execute("SELECT state,problem FROM admin_calls").fetchone()
        self.assertEqual((state, seen), ("skip", [problem]))

    def test_publication_toggle_after_process_creation_does_not_block_review(self):
        apply_control(self.r, self.p, self.control(auto_publish=True, publication_mode="tiered"), details=False)
        case = self.r.feedback(self.p, "root", "Project convention", "project")
        seen = []

        def change():
            apply_control(self.r, self.p, self.control(request_id="no-publish", auto_publish=False), details=False)

        with patch("agent_learning.admin.subprocess.Popen", side_effect=_startup_change(
                change, fake_reviewer(callback=lambda packet, _: seen.append(packet["problem"]["id"])))):
            result = admin_once(self.r, self.p, case["id"])
        self.assertEqual(result["status"], "skip", result)
        self.assertEqual(seen, [case["id"]])

    def test_revision_committed_while_preparing_pipe_blocks_the_first_byte(self):
        case = self.r.feedback(self.p, "root", "Open correction boundary", "project")
        process = Mock(pid=4242, returncode=None)
        process.wait.return_value = 0
        process.poll.return_value = None
        writer = Mock()

        def prepare(_):
            with self.r.transaction():
                self.r.db.execute("UPDATE problems SET revision=revision+1 WHERE project=? AND id=?", (self.p, case["id"]))
            return writer

        with (patch("agent_learning.admin.subprocess.Popen", return_value=process),
              patch("agent_learning.admin_handoff._nonblocking_pipe_writer", side_effect=prepare)):
            result = admin_once(self.r, self.p, case["id"])
        writer.assert_not_called()
        process.communicate.assert_not_called()
        self.assertEqual(result["usage"]["execution"]["reason_code"], "review_context_changed")
        self.assertFalse(result["usage"]["execution"]["input_submission_attempted"])

    def test_pipe_backpressure_rechecks_pause_after_waiting_outside_sqlite(self):
        case = self.r.feedback(self.p, "root", "Backpressure boundary", "project")
        process = Mock(pid=4242, returncode=None)
        process.wait.return_value = 0
        process.poll.return_value = None

        def write(_):
            self.assertTrue(self.r.db.in_transaction)
            raise BlockingIOError

        def wait(_):
            self.assertFalse(self.r.db.in_transaction)
            apply_control(self.r, self.p, self.control(enabled=False), details=False)

        writer = Mock(side_effect=write)
        with (patch("agent_learning.admin.subprocess.Popen", return_value=process),
              patch("agent_learning.admin_handoff._nonblocking_pipe_writer", return_value=writer),
              patch("agent_learning.admin_handoff.time", SimpleNamespace(monotonic=time.monotonic, sleep=wait))):
            result = admin_once(self.r, self.p, case["id"])
        writer.assert_called_once()
        process.communicate.assert_not_called()
        self.assertEqual(result["usage"]["execution"]["reason_code"], "review_context_changed")
        self.assertFalse(result["usage"]["execution"]["input_submission_attempted"])


class PhaseInputFenceTests(unittest.TestCase):
    setUp = phase_fixtures.PhaseReviewTests.setUp
    phase = phase_fixtures.PhaseReviewTests.phase

    def test_phase_member_revision_after_process_creation_blocks_the_batch_input(self):
        self.phase("first")
        self.phase("second", "Independent build convention")

        def change():
            case_id = self.r.db.execute("SELECT problem_id FROM phase_review_members WHERE state='pending' LIMIT 1").fetchone()[0]
            self.r.db.execute("UPDATE problems SET revision=revision+1 WHERE project=? AND id=?", (self.p, case_id))

        def no_input(_):
            self.fail("review input was delivered for an outdated phase member")

        with patch("agent_learning.admin.subprocess.Popen", side_effect=_startup_change(
                change, phase_fixtures.reviewer(callback=no_input))) as start:
            result = admin_once(self.r, self.p)
        start.assert_called_once()
        self.assertEqual(result["status"], "failed", result)
        execution = result["usage"]["execution"]
        self.assertEqual(execution["reason_code"], "review_context_changed")
        self.assertFalse(execution["input_submission_attempted"])


if __name__ == "__main__":
    unittest.main()
