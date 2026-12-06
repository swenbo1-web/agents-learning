"""Trusted event correction retains audit and suppresses replay and evidence."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from agent_learning.cli import main
from agent_learning.runtime import ContractError, Runtime
from agent_learning.runtime_storage import STORAGE_SCHEMA
from agent_learning.storage_project_archive import export_project_archive, restore_project_archive


class EventInvalidationTests(unittest.TestCase):
    def setUp(self):
        sandbox = TemporaryDirectory(prefix="event-correction-")
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name)
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.home = self.root / "home"
        self.runtime = Runtime(self.home, config={})
        self.addCleanup(self.runtime.close)
        self.project = self.runtime.project(self.workspace)

    def event(self, kind="PostToolUse", *, payload=None, outcome="reported"):
        return self.runtime.record_event(self.project, "chat", kind, payload or {}, outcome=outcome)

    def test_project_digest_and_repeated_confirmation(self):
        event = self.event(outcome="succeeded")
        other = self.runtime.project(self.root)
        with self.assertRaisesRegex(ContractError, "current project"):
            self.runtime.invalidate_event(other, event["id"], "wrong project")
        with self.assertRaisesRegex(ContractError, "capture changed"):
            self.runtime.invalidate_event(self.project, event["id"], "misrecorded", expected_capture_digest="0" * 64)
        correction = self.runtime.invalidate_event(self.project, event["id"], "misrecorded",
                                                  expected_capture_digest=event["capture_digest"])
        self.assertEqual(correction["original_outcome"], "succeeded")
        self.assertFalse(correction["replayed"])
        retry = self.runtime.invalidate_event(self.project, event["id"], "misrecorded")
        self.assertEqual(retry, {**correction, "replayed": True})
        self.assertEqual(self.runtime.db.execute("SELECT COUNT(*) FROM event_invalidations").fetchone()[0], 1)
        with self.assertRaisesRegex(ContractError, "already been invalidated"):
            self.runtime.invalidate_event(self.project, event["id"], "different reason")
        authority = self.event("ExecutionApproval")
        with self.assertRaisesRegex(ContractError, "eligible evidence"):
            self.runtime.invalidate_event(self.project, authority["id"], "wrong")

    def test_root_correction_retires_correlated_stop_and_segments(self):
        provider = self.event("AntigravityPublicResponse", payload={"text": "misbound observed body"})
        stop = self.event("Stop", payload={"proven_public_response_event": provider["id"]})
        segment = self.event("PublicMessageSegment", payload={"public_message_id": stop["id"], "text": "bad text"})
        other = self.event("PostToolUse", outcome="failed")
        self.runtime.invalidate_event(self.project, provider["id"], "wrong trajectory")
        rows = self.runtime.db.execute("SELECT id,outcome FROM events WHERE project=?", (self.project,))
        self.assertEqual(dict(rows), {provider["id"]: "invalidated", stop["id"]: "invalidated",
                                     segment["id"]: "invalidated", other["id"]: "failed"})
        roots = self.runtime.db.execute("SELECT DISTINCT root_event_id FROM event_invalidations").fetchall()
        self.assertEqual([row[0] for row in roots], [provider["id"]])

    def test_small_capture_retains_independence_and_bounded_feedback_lineage(self):
        self.runtime.config["event_max_chars"] = 128
        sources = [self.event(outcome="failed") for _ in range(8)]
        refs = [event["id"] for event in sources]
        self.runtime.feedback(self.project, "chat", "Compact feedback", event_refs=refs, resolution="long " * 100)
        self.runtime.feedback(self.project, "chat", "Compact feedback", resolution="confirmed separately")
        rows = self.runtime.db.execute("SELECT id,payload FROM events WHERE type='Feedback' ORDER BY rowid").fetchall()
        self.assertTrue(all(len(row["payload"]) <= 128 for row in rows))
        self.assertEqual([json.loads(row["payload"])["source_event_refs"] for row in rows], [None, []])
        self.runtime.invalidate_event(self.project, refs[-1], "faulty source at the end of the list")
        self.assertEqual(dict(self.runtime.db.execute("SELECT id,outcome FROM events WHERE type='Feedback'")),
                         {rows[0]["id"]: "invalidated", rows[1]["id"]: "reported"})

    def test_tool_replay_keeps_invalidated_result_and_true_failure(self):
        self.runtime.task_update(self.project, "chat", "Inspect both diagnostics", {"mode": "analysis"})

        def hook(kind, **parts):
            return self.runtime.handle_hook({"hook_event_name": kind, "cwd": str(self.workspace),
                                             "session_id": "chat", **parts})

        for name in ("wrong", "genuine"):
            hook("PreToolUse", tool_name="Write", tool_use_id=name, tool_input={"file_path": name})
            hook("PostToolUse", tool_name="Write", tool_use_id=name,
                 tool_response={"exit_code": 1, "output": name})
        rows = self.runtime.db.execute("SELECT * FROM events WHERE type='PostToolUse' ORDER BY rowid").fetchall()
        wrong, genuine = rows
        self.assertEqual([wrong["outcome"], genuine["outcome"]], ["failed", "failed"])
        self.runtime.invalidate_event(self.project, wrong["id"], "false observation")
        observation = {}
        self.runtime.handle_hook({"hook_event_name": "PostToolUse", "cwd": str(self.workspace),
                                  "session_id": "chat", "tool_name": "Write", "tool_use_id": "wrong",
                                  "tool_response": {"exit_code": 1, "output": "wrong"}}, _context_outcome=observation)
        self.assertTrue(observation["event_invalidated"])
        after = self.runtime.db.execute("SELECT id,outcome FROM events WHERE type='PostToolUse' ORDER BY rowid").fetchall()
        self.assertEqual([tuple(row) for row in after], [(wrong["id"], "invalidated"), (genuine["id"], "failed")])
        faults = dict(self.runtime.db.execute("SELECT source_event_id,state FROM context_faults"))
        self.assertEqual(faults, {wrong["id"]: "done", genuine["id"]: "pending"})

    def test_cli_requires_explicit_confirmation_and_archive_keeps_status_only(self):
        event = self.event(payload={"sentinel": "incorrect body"})
        command = ["--home", str(self.home), "--workspace", str(self.workspace), "event-invalidate", event["id"],
                   "--reason", "incorrect event"]
        with redirect_stderr(io.StringIO()):
            self.assertEqual(main(command), 1)
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(main([*command, "--confirm"]), 0)
        self.assertEqual(json.loads(output.getvalue())["status"], "invalidated")
        archive = self.root / "project.gz"
        export_project_archive(self.home, self.workspace, archive)
        destination = self.root / "restored.sqlite3"
        restore_project_archive(archive, destination)
        self.assertNotIn(b"incorrect body", destination.read_bytes())
        row = self.runtime.db.execute("SELECT payload,outcome FROM events WHERE id=?", (event["id"],)).fetchone()
        self.assertIn("incorrect body", row["payload"])
        self.assertEqual(row["outcome"], "invalidated")

    def test_cli_rejects_old_schema_before_opening_runtime_or_fencing_handles(self):
        from unittest.mock import patch
        event = self.event(outcome="reported")
        context = self.runtime.register_context(self.project, "old-connection")
        self.runtime.db.execute(f"PRAGMA user_version={STORAGE_SCHEMA - 1}")
        command = ["--home", str(self.home), "--workspace", str(self.workspace), "event-invalidate",
                   event["id"], "--reason", "incorrect record", "--confirm"]
        try:
            with patch("agent_learning.cli.Runtime", side_effect=AssertionError("CLI silently opened writable Runtime")):
                for event_id in (event["id"], "unregistered-event"):
                    with self.subTest(event_id=event_id), redirect_stderr(io.StringIO()) as output:
                        self.assertEqual(main([*command[:5], event_id, *command[6:]]), 1)
                        self.assertIn("explicitly upgraded", json.loads(output.getvalue())["reason"])
            self.assertEqual(self.runtime.db.execute("PRAGMA user_version").fetchone()[0], STORAGE_SCHEMA - 1)
            self.assertEqual(self.runtime.access_context(self.project, context["context_handle"])["project_id"], self.project)
            self.assertEqual(self.runtime.db.execute("SELECT COUNT(*) FROM event_invalidations").fetchone()[0], 0)
        finally:
            self.runtime.db.execute(f"PRAGMA user_version={STORAGE_SCHEMA}")

    def test_cli_invalid_target_or_request_does_not_register_a_host(self):
        from unittest.mock import patch

        authority = self.event("ExecutionApproval")
        valid = self.event()
        command = ["--home", str(self.home), "--workspace", str(self.workspace), "--host-instance", "unused-correction",
                   "event-invalidate"]
        with patch("agent_learning.cli.Runtime", side_effect=AssertionError("rejected request opened Runtime")):
            for target, reason, message in ((authority["id"], "valid reason", "eligible evidence"),
                                            (valid["id"], "", "invalidation reason"),
                                            ("missing", "valid reason", "current project")):
                with self.subTest(target=target, reason=reason), redirect_stderr(io.StringIO()) as output:
                    self.assertEqual(main([*command, target, "--reason", reason, "--confirm"]), 1)
                    self.assertIn(message, json.loads(output.getvalue())["reason"])

    def test_legacy_feedback_lineage_stays_within_a_bounded_lookup_budget(self):
        from agent_learning.review_evidence import available_event_sql

        source = self.event(outcome="failed")
        first = self.runtime.feedback(self.project, "chat", "Repeated observation", event_refs=[source["id"]])
        for number in range(200):
            self.runtime.feedback(self.project, "chat", "Repeated observation", resolution=f"entry {number}")
        db = self.runtime.db
        db.execute("UPDATE events SET payload=json_remove(payload,'$.source_event_refs') WHERE type='Feedback'")
        remaining = 500

        def step():
            nonlocal remaining
            remaining -= 1
            return int(remaining == 0)

        db.set_progress_handler(step, 1000)
        try:
            count = db.execute(f"SELECT SUM({available_event_sql('e')}) FROM problem_events p "
                               "JOIN events e ON e.id=p.event AND e.project=? WHERE p.problem=? AND e.type='Feedback'",
                               (self.project, first["id"])).fetchone()[0]
        finally:
            db.set_progress_handler(None, 0)
        self.assertEqual(count, 201)

    def test_dense_legacy_correction_only_expands_affected_sources(self):
        earlier = self.event("Feedback")
        root = self.event(outcome="failed")
        case = self.runtime._problem(self.project, "chat", "Dense legacy case", "operation", [root["id"]])
        db = self.runtime.db
        size = 240
        attempts = [(f"attempt-{number}", "PostToolUse", "failed", "{}") for number in range(size)]
        feedback = [(f"legacy-{number}", "Feedback", "reported", "{}") for number in range(size)]
        independent = self.event("Feedback", payload={"source_event_refs": []})
        with self.runtime.transaction():
            db.executemany("INSERT INTO events(id,project,conversation,type,outcome,payload,created) VALUES(?,?,?,?,?,?,0)",
                           ((identity, self.project, "chat", kind, outcome, payload)
                            for identity, kind, outcome, payload in attempts + feedback))
            db.executemany("INSERT INTO problem_events(problem,event,role) VALUES(?,?,?)",
                           [(case["id"], row[0], "attempt") for row in attempts]
                           + [(case["id"], identity, "feedback")
                              for identity in [earlier["id"], independent["id"], *(row[0] for row in feedback)]])
        remaining = 500

        def step():
            nonlocal remaining
            remaining -= 1
            return int(remaining == 0)

        db.set_progress_handler(step, 1000)
        try:
            result = self.runtime.invalidate_event(self.project, root["id"], "confirmed recording error")
        finally:
            db.set_progress_handler(None, 0)
        self.assertEqual(result["status"], "invalidated")
        self.assertEqual(dict(db.execute("SELECT outcome,COUNT(*) FROM events GROUP BY outcome")),
                         {"failed": size, "invalidated": size + 1, "reported": 2})
        self.assertEqual(dict(db.execute("SELECT root_event_id,COUNT(*) FROM event_invalidations GROUP BY root_event_id")),
                         {root["id"]: size + 1})

    def test_schema25_upgrade_preserves_evidence_and_fences_sessions(self):
        event = self.event(outcome="failed")
        access = self.runtime.register_context(self.project, "chat")
        self.runtime.db.execute("DROP TABLE event_invalidations")
        self.runtime.db.execute("PRAGMA user_version=25")
        upgraded = Runtime(self.home, config={})
        self.addCleanup(upgraded.close)
        self.assertEqual(upgraded.db.execute("PRAGMA user_version").fetchone()[0], STORAGE_SCHEMA)
        self.assertEqual(dict(upgraded.db.execute("SELECT * FROM events WHERE id=?", (event["id"],)).fetchone()), event)
        with self.assertRaises(ContractError):
            upgraded.access_context(self.project, access["context_handle"])
        self.assertEqual(upgraded.db.execute("SELECT COUNT(*) FROM event_invalidations").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
