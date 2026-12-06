"""Stage review checks live source availability without rewriting observations."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

from agent_learning.phase_review import configure, delivery_registration, packet, prepare, seal, status
from agent_learning.phase_seal_recovery import recover, request
from agent_learning.runtime import ContractError, Runtime


class PhaseInvalidationTests(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory(prefix="alp-phase-invalidation-")
        self.addCleanup(sandbox.cleanup)
        root = Path(sandbox.name)
        self.workspace = root / "project"
        self.workspace.mkdir()
        self.runtime = Runtime(root / "home", config={"admin": {"enabled": True, "command": [sys.executable],
                                                                "max_input_chars": 16000, "auto_publish": False}})
        self.addCleanup(self.runtime.close)
        self.project = self.runtime.project(self.workspace)
        with self.runtime.transaction():
            configure(self.runtime, self.project, {"mode": "phase", "every_phases": 1}, 0)

    def stage(self, conversation, *, source=None, defer_seal=False):
        task = self.runtime.task_update(self.project, conversation, "Synthetic stage " + conversation)
        prompt = self.runtime.record_event(self.project, conversation, "UserPromptSubmit",
            {"prompt": "Inspect module " + conversation}, outcome="reported", task_id=task["id"], task_revision=1)
        self.runtime.task_update(self.project, conversation, task["goal"], status="delivered",
            expected_task_id=task["id"], expected_write_version=task["write_version"])
        body = {"last_assistant_message": "Observed public delivery " + conversation,
                "host_epoch": 0}
        if source:
            body["proven_public_response_event"] = source["id"]
        stop = self.runtime.record_event(self.project, conversation, "Stop", body, outcome="reported",
            task_id=task["id"], task_revision=1)
        with self.runtime.transaction():
            if defer_seal:
                self.assertIsNotNone(request(self.runtime, self.project, stop["id"], self.workspace, conversation))
            else:
                seal(self.runtime, self.project, conversation, stop["id"])
        return prompt, stop

    def invalidate(self, event):
        with self.runtime.transaction():
            self.runtime.db.execute("UPDATE events SET outcome='invalidated' WHERE project=? AND id=?",
                                    (self.project, event["id"]))

    def test_pending_stop_proof_disappears_before_local_recovery(self):
        source = self.runtime.record_event(self.project, "first", "AntigravityPublicResponse", {}, outcome="reported")
        _, stop = self.stage("first", source=source, defer_seal=True)
        self.assertEqual(status(self.runtime, self.project)["local_seal_pending_count"], 1)
        self.invalidate(source)
        self.assertEqual(status(self.runtime, self.project)["local_seal_pending_count"], 0)
        self.assertEqual(delivery_registration(self.runtime, self.project)["state"], "unobserved")
        with self.runtime.transaction():
            seal(self.runtime, self.project, "first", stop["id"])
            recover(self.runtime, self.project, force=True)
        self.assertEqual(self.runtime.db.execute("SELECT COUNT(*) FROM phase_seal_requests").fetchone()[0], 0)
        self.assertEqual(self.runtime.db.execute("SELECT COUNT(*) FROM phase_review_batches").fetchone()[0], 0)
        self.assertEqual(self.runtime.db.execute("SELECT state FROM review_phases").fetchone()[0], "awaiting_stop")
        self.assertEqual(self.runtime.db.execute("SELECT outcome FROM events WHERE id=?", (stop["id"],)).fetchone()[0],
                         "reported")

    def test_frozen_batch_rejects_an_invalidated_terminal(self):
        _, stop = self.stage("first")
        initial = self.runtime.db.execute("SELECT problem_id FROM phase_review_batches").fetchone()[0]
        self.assertIsNotNone(packet(self.runtime, self.project, initial))
        self.invalidate(stop)
        with self.assertRaisesRegex(ContractError, "phase review source invalidated"):
            packet(self.runtime, self.project, initial, _local_recheck=True)
        with self.runtime.transaction():
            prepare(self.runtime, self.project, force=True)
        self.assertEqual(self.runtime.db.execute("SELECT state FROM phase_review_batches").fetchone()[0], "stale")
        self.assertEqual(self.runtime.db.execute("SELECT state FROM review_phases").fetchone()[0], "invalidated")
        self.assertEqual(self.runtime.db.execute("SELECT COUNT(*) FROM admin_calls").fetchone()[0], 0)

    def test_frozen_material_is_removed_without_rejecting_unrelated_failed_evidence(self):
        prompt, stop = self.stage("first")
        initial = self.runtime.db.execute("SELECT problem_id,packet FROM phase_review_batches").fetchone()
        self.assertIn(prompt["id"], initial["packet"])
        self.invalidate(prompt)
        with self.assertRaisesRegex(ContractError, "phase review source invalidated"):
            packet(self.runtime, self.project, initial["problem_id"])
        failure = self.runtime.record_event(self.project, "second", "PostToolUse",
            {"tool_name": "compiler", "tool_response": {"exit_code": 1}}, outcome="failed")
        with self.runtime.transaction():
            problem = self.runtime._problem(self.project, "second", "Preserve compiler failure", "operation", [failure["id"]])
            prepare(self.runtime, self.project, force=True)
        pending = self.runtime.db.execute("SELECT packet FROM phase_review_batches WHERE state='pending'").fetchone()
        self.assertIsNotNone(pending)
        fresh = json.loads(pending[0])
        self.assertNotIn(prompt["id"], pending[0])
        self.assertIn(stop["id"], pending[0])
        self.assertTrue(fresh["items"])
        event = self.runtime.review_packet(self.project, problem["id"])["events"][0]
        self.assertEqual((event["id"], event["outcome"]), (failure["id"], "failed"))


if __name__ == "__main__":
    unittest.main()
