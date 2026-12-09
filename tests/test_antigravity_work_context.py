"""Exercise Antigravity history shaping through completed native callbacks."""

import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

from agent_learning.antigravity import AntigravityAdapter
from agent_learning.mcp import Server
from agent_learning.runtime import Runtime, encode
from agent_learning.work_files import normalize_file_target


class AntigravityWorkContextTests(unittest.TestCase):
    QUERY = "ledgerchecksum reconciliation"
    SUMMARY = "The ledgerchecksum reconciliation orders recovered batches."
    FAILURE_QUERY = "damagedchecksum reproduction"

    def setUp(self):
        base = Path(__file__).resolve().parents[1] / "build" / "local" / "ag-work-context-tests"
        base.mkdir(parents=True, exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=base)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.workspace = self.root / "workspace"
        self.home = self.root / "home"
        for path in (self.workspace, self.home, self.root / "tmp", self.root / "codex", self.root / "releases"):
            path.mkdir()
        config = self.root / "config.json"
        config.write_text("{}", encoding="utf-8")
        environment = {
            "ALP_HOME": str(self.home), "ALP_CONFIG": str(config),
            "ALP_RUNTIME_STORE": str(self.root / "releases"), "CODEX_HOME": str(self.root / "codex"),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        environment.update({name: str(self.root / "tmp") for name in ("TMP", "TEMP", "TMPDIR")})
        isolated = patch.dict(os.environ, environment)
        isolated.start()
        self.addCleanup(isolated.stop)
        self.runtime = Runtime(self.home, host="antigravity", config={
            "admin": {"enabled": False}, "scheduler": {"enabled": False}, "hindsight": {"enabled": False},
        })
        self.addCleanup(self.runtime.close)
        self.project = self.runtime.project(self.workspace)
        self.conversation = self.runtime.host_conversation("current")
        self.adapter = AntigravityAdapter(self.runtime, self.workspace)
        source = self.runtime.host_conversation("source")
        self.adapter.handle("Stop", self.event(conversationId="source", executionNum=1, fullyIdle=True,
            terminationReason="model_stop", finalModelOutput=self.SUMMARY))
        memory = self.runtime.db.execute("SELECT id FROM work_memories WHERE project=? AND conversation=?",
                                         (self.project, source)).fetchone()
        self.assertIsNotNone(memory)
        self.memory = memory["id"]

    def event(self, **fields):
        return {"conversationId": "current", "workspacePaths": [str(self.workspace)], **fields}

    def invoke(self, invocation, **fields):
        fields = {"initialNumSteps": invocation + 1, "lastUserInput": self.QUERY, **fields}
        return self.adapter.handle("PreInvocation", self.event(invocationNum=invocation, **fields))

    def work_cards(self, output):
        return [json.loads(line.removeprefix("[工作历史] "))
                for step in output.get("injectSteps", ()) if "ephemeralMessage" in step
                for line in step["ephemeralMessage"].splitlines() if line.startswith("[工作历史] ")]

    def work_card(self, output):
        cards = self.work_cards(output)
        matches = [card for card in cards if card["memory_id"] == self.memory]
        self.assertEqual(len(matches), 1, cards)
        return matches[0]

    def user_transcript(self, *requests):
        artifact = self.root / "brain" / "current"
        transcript = artifact / ".system_generated" / "logs" / "transcript.jsonl"
        transcript.parent.mkdir(parents=True, exist_ok=True)
        rows = [{"step_index": index, "type": "USER_INPUT", "source": "USER_EXPLICIT", "status": "DONE",
                 "content": request} for index, request in enumerate(requests)]
        transcript.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        return {"artifactDirectoryPath": str(artifact), "transcriptPath": str(transcript)}

    def assert_complete_card(self, output):
        card = self.work_card(output)
        self.assertIn("ledgerchecksum reconciliation", card["summary"])
        return card

    def observe_failure(self, conversation="failed", step=1, *, error=None, file=None):
        tool = ({"name": "run_command", "args": {"CommandLine": "localfixture damagedchecksum reproduction"}}
                if file is None else {"name": "view_file", "args": {"AbsolutePath": str(file)}})
        self.adapter.handle("PostToolUse", self.event(conversationId=conversation, stepIdx=step, toolCall=tool,
            error=error or "The damagedchecksum reproduction lost the ledger."))
        event = self.runtime.db.execute("SELECT m.id,m.body FROM work_memories m JOIN events e "
            "ON e.project=m.project AND e.id=m.event_id WHERE m.project=? AND m.conversation=? "
            "AND e.type='PostToolUse' ORDER BY e.rowid DESC LIMIT 1",
            (self.project, self.runtime.host_conversation(conversation))).fetchone()
        self.assertIsNotNone(event)
        return event

    def expose_file_summary(self):
        path = self.workspace / "ledger.py"
        path.write_text("reconcile_ledger = True\n", encoding="utf-8")
        link = normalize_file_target(str(path), self.workspace)
        raw = {"last_assistant_message": self.SUMMARY}
        with self.runtime.transaction():
            event, _ = self.runtime._event(self.project, self.runtime.host_conversation("file-source"),
                                            "Stop", raw, outcome="reported")
            self.runtime.db.execute("INSERT INTO work_file_links VALUES(?,?,?,?,?,?,?)", (
                self.project, event["id"], link["checkout_key"], link["relative_path"],
                link["path_key"], "read_target", encode(link["version"])))
            self.memory = self.runtime._work_capture_event(
                self.project, event["id"], self.workspace, raw=raw)["memory_id"]
        handle = self.runtime.register_context(self.project, self.conversation)["context_handle"]
        server = Server(self.runtime, self.project, context_handle=handle, workspace=self.workspace)
        self.addCleanup(server.close)
        result = server.call("work_memory_search", {"file_path": str(path)})
        self.assertTrue(any(item["memory_id"] == self.memory for item in result["items"]))
        return path, event["id"]

    def test_distinct_invocation_uses_index_and_exact_replay_keeps_receipt(self):
        first = self.assert_complete_card(self.invoke(1))
        second_response = self.invoke(2)
        second = self.work_card(second_response)
        self.assertNotIn("summary", second)
        self.assertIn("ledgerchecksum", second["title"])
        self.assertNotIn("[truncated]", second["title"])
        self.assertEqual(second["revision"], first["revision"])
        self.assertTrue(second["read_required"])
        self.assertEqual(self.invoke(2), second_response)
        self.assertEqual(self.runtime.db.execute(
            "SELECT COUNT(*) FROM antigravity_receipts WHERE conversation=? AND kind='PreInvocation' AND state='complete'",
            (self.conversation,)).fetchone()[0], 2)

    def test_short_index_fits_tight_budget_after_complete_native_delivery(self):
        def history_cost(output):
            return sum(len(line) + 1 for step in output.get("injectSteps", ())
                       for line in step["ephemeralMessage"].splitlines()
                       if line.startswith(("工作历史索引", "[工作历史] ")))

        first = self.invoke(1)
        self.assert_complete_card(first)
        replay = self.invoke(2)
        index = self.work_card(replay)
        self.assertNotIn("summary", index)
        self.assertIn("ledgerchecksum", index["title"])
        budget = history_cost(replay)
        self.assertLess(budget, history_cost(first))

        with patch.dict(self.runtime.config["work_memory"], {"max_context_chars": budget}):
            self.assertEqual(self.work_card(self.invoke(3)), index)
            unseen = self.invoke(1, conversationId="unseen")
        self.assertLessEqual(history_cost(unseen), budget)
        self.assertIsNone(self.runtime.db.execute(
            "SELECT 1 FROM work_notice_delivery WHERE project=? AND conversation=? "
            "AND path_key LIKE 'ag-work-refresh:%'",
            (self.project, self.runtime.host_conversation("unseen"))).fetchone())
        self.assert_complete_card(self.invoke(2, conversationId="unseen"))

    def test_elapsed_refresh_is_measured_from_full_card_not_short_replays(self):
        start = time.time()
        with patch("time.time", return_value=start):
            self.assert_complete_card(self.invoke(1))
        with patch("time.time", return_value=start + 170):
            self.assertNotIn("summary", self.work_card(self.invoke(2)))
        with patch("time.time", return_value=start + 181):
            self.assert_complete_card(self.invoke(3))

    def test_fifteen_invocations_without_transcript_keep_bounded_full_refreshes(self):
        start = time.time()
        cards = []
        for offset in range(15):
            with patch("time.time", return_value=start + offset * 60):
                cards.append(self.work_card(self.invoke(offset + 1)))
        self.assertEqual([offset for offset, card in enumerate(cards) if "summary" in card], [0, 3, 6, 9, 12])
        self.assertTrue(all(card["read_required"] and card["revision"] == cards[0]["revision"] for card in cards))
        self.assertLess(sum(len(json.dumps(card)) for card in cards), 15 * len(json.dumps(cards[0])))
        self.assertEqual(self.runtime.db.execute(
            "SELECT COUNT(*) FROM events WHERE conversation=? AND type='AntigravityPublicWindow'",
            (self.conversation,)).fetchone()[0], 0)

    def test_different_complete_input_can_refresh_the_same_card_without_transcript(self):
        self.assert_complete_card(self.invoke(1))
        self.assertNotIn("summary", self.work_card(self.invoke(2)))
        self.assert_complete_card(self.invoke(3, lastUserInput="ledgerchecksum recovered batches"))

    def test_task_change_refreshes_same_material(self):
        self.assert_complete_card(self.invoke(1))
        self.assertNotIn("summary", self.work_card(self.invoke(2)))
        task = self.runtime.task_update(self.project, self.conversation, self.QUERY,
                                        {"mode": "analysis"}, new_task=True)
        self.assert_complete_card(self.invoke(3))
        changes = (
            {"scope": {"mode": "analysis", "verification": ["catalog rechecked"]}},
            {"status": "delivered"},
            {"resume": True},
            {"new_task": True},
        )
        for invocation, change in enumerate(changes, 4):
            with self.subTest(change=change):
                task = self.runtime.task_update(self.project, self.conversation, self.QUERY,
                                                expected_task_id=task["id"],
                                                expected_write_version=task["write_version"], **change)
                self.assert_complete_card(self.invoke(invocation))

    def test_result_progress_keeps_index_but_invalidates_stale_native_replay(self):
        task = self.runtime.task_update(self.project, self.conversation, self.QUERY,
                                        {"mode": "analysis"}, new_task=True)
        first = self.assert_complete_card(self.invoke(1))
        progress = self.runtime.task_update(self.project, self.conversation, self.QUERY,
            {"mode": "analysis", "result": {"progress": "catalog inspected"}},
            expected_task_id=task["id"], expected_write_version=task["write_version"])
        boundary = ("id", "revision", "execution_epoch", "status")
        self.assertEqual([progress[key] for key in boundary], [task[key] for key in boundary])
        self.assertEqual(progress["write_version"], task["write_version"] + 1)

        self.assertEqual(self.invoke(1), {})
        index = self.work_card(self.invoke(2))
        self.assertNotIn("summary", index)
        self.assertEqual(index["revision"], first["revision"])
        self.assertTrue(index["read_required"])

    def test_unfinished_native_receipt_does_not_mark_the_full_card_seen(self):
        self.runtime.db.execute("""CREATE TEMP TRIGGER test_fail_native_receipt
            BEFORE UPDATE OF state ON antigravity_receipts
            WHEN OLD.kind='PreInvocation' AND NEW.state='complete'
            BEGIN SELECT RAISE(ABORT, 'synthetic incomplete receipt'); END""")
        try:
            with self.assertRaisesRegex(sqlite3.IntegrityError, "synthetic incomplete receipt"):
                self.invoke(1)
        finally:
            self.runtime.db.execute("DROP TRIGGER test_fail_native_receipt")
        self.assertEqual(self.runtime.db.execute(
            "SELECT state FROM antigravity_receipts WHERE conversation=? AND kind='PreInvocation'",
            (self.conversation,)).fetchone()[0], "pending")
        self.assert_complete_card(self.invoke(2))

    def test_identical_text_in_a_new_verified_user_step_refreshes_material(self):
        boundaries = self.user_transcript(self.QUERY)
        self.assert_complete_card(self.invoke(1, initialNumSteps=1, **boundaries))
        self.assertNotIn("summary", self.work_card(self.invoke(2, initialNumSteps=1, **boundaries)))
        boundaries = self.user_transcript(self.QUERY, self.QUERY)
        self.assert_complete_card(self.invoke(3, initialNumSteps=2, **boundaries))
        self.assertEqual(self.runtime.db.execute(
            "SELECT COUNT(*) FROM events WHERE conversation=? AND type='AntigravityPublicWindow'",
            (self.conversation,)).fetchone()[0], 3)

    def test_many_ordinary_invocations_index_the_same_truncated_observed_failure(self):
        event = self.observe_failure(error="The damagedchecksum reproduction failed. " * 40)
        self.assertTrue(json.loads(event["body"])["coverage"]["truncated"])
        self.memory = event["id"]
        start = time.time()
        cards = []
        for index in range(77):
            with patch("time.time", return_value=start + index * 32):
                cards.append(self.work_card(self.invoke(index + 1, lastUserInput=self.FAILURE_QUERY)))
        full = cards[0]
        self.assertIn("damagedchecksum", full["summary"])
        self.assertEqual([i for i, card in enumerate(cards) if "summary" in card], list(range(0, 77, 6)))
        for card in cards:
            self.assertEqual(card["state"], "failed")
            self.assertEqual(card["validation_level"], "tool_observed")
            self.assertEqual(card["revision"], full["revision"])
            self.assertTrue(card["read_required"])
            self.assertEqual(card["source_coverage"], "partial")
        self.assertLess(sum(len(encode(card)) for card in cards), 77 * len(encode(full)))

    def test_verified_user_step_delivers_one_old_failed_card_across_77_invocations(self):
        self.memory = self.observe_failure(error="The damagedchecksum reproduction failed. " * 40)["id"]
        request = (f"<USER_REQUEST>\n{self.FAILURE_QUERY}\n</USER_REQUEST>\n<ADDITIONAL_METADATA>\n"
                   "The current local time is: 2026-12-01T23:32:42+08:00.\n</ADDITIONAL_METADATA>")
        boundaries = self.user_transcript(request)
        start = time.time()
        cards = []
        for index in range(77):
            with patch("time.time", return_value=start + index * 32):
                output = self.invoke(index, initialNumSteps=1, lastUserInput=self.FAILURE_QUERY, **boundaries)
            cards.extend(card for card in self.work_cards(output) if card["memory_id"] == self.memory)
        first, = cards
        self.assertIn("damagedchecksum", first["summary"])
        self.assertEqual(first["source_coverage"], "partial")

        boundaries = self.user_transcript(request, request)
        with patch("time.time", return_value=start + 77 * 32):
            refreshed = self.work_card(self.invoke(77, initialNumSteps=2,
                                                  lastUserInput=self.FAILURE_QUERY, **boundaries))
        self.assertEqual(refreshed, first)

    def test_verified_failure_identity_changes_when_its_source_changes(self):
        self.memory = self.observe_failure()["id"]
        boundaries = self.user_transcript(self.FAILURE_QUERY)
        fields = dict(initialNumSteps=1, lastUserInput=self.FAILURE_QUERY, **boundaries)
        self.assertIn("summary", self.work_card(self.invoke(0, **fields)))
        self.assertFalse(any(card["memory_id"] == self.memory for card in self.work_cards(self.invoke(1, **fields))))
        fresh = self.observe_failure(step=2)
        self.assertNotEqual(fresh["id"], self.memory)
        self.memory = fresh["id"]
        self.assertIn("summary", self.work_card(self.invoke(2, **fields)))

    def test_tight_budget_preserves_partial_failure_evidence_label(self):
        self.memory = self.observe_failure(error="The damagedchecksum reproduction failed. " * 40)["id"]
        output = self.invoke(1, lastUserInput=self.FAILURE_QUERY, conversationId="budget-sizing")
        full = self.work_card(output)
        self.assertEqual(full["source_coverage"], "partial")
        used = sum(len(line) + 1 for step in output["injectSteps"] for line in step["ephemeralMessage"].splitlines()
                   if line.startswith(("工作历史索引", "[工作历史] ")))
        budget = used - 1
        boundaries = self.user_transcript(self.FAILURE_QUERY)
        fields = dict(initialNumSteps=1, lastUserInput=self.FAILURE_QUERY, **boundaries)
        with patch.dict(self.runtime.config["work_memory"], {"max_context_chars": budget}):
            tight = self.work_card(self.invoke(0, **fields))
        self.assertNotIn("summary", tight)
        self.assertEqual(tight["source_coverage"], "partial")
        self.assertIn("summary", self.work_card(self.invoke(1, **fields)))
        self.assertFalse(any(card["memory_id"] == self.memory for card in self.work_cards(self.invoke(2, **fields))))

    def test_a_new_failure_source_is_not_shortened_by_the_old_receipt(self):
        self.memory = self.observe_failure()["id"]
        self.assertIn("summary", self.work_card(self.invoke(1, lastUserInput=self.FAILURE_QUERY)))
        self.assertNotIn("summary", self.work_card(self.invoke(2, lastUserInput=self.FAILURE_QUERY)))
        fresh = self.observe_failure(step=2)
        self.assertNotEqual(fresh["id"], self.memory)
        self.memory = fresh["id"]
        self.assertIn("summary", self.work_card(self.invoke(3, lastUserInput=self.FAILURE_QUERY)))

    def test_file_associated_failure_still_returns_the_original_summary(self):
        file = self.workspace / "ledger.md"
        file.write_text("damagedchecksum reproduction", encoding="utf-8")
        self.memory = self.observe_failure(file=file)["id"]
        for invocation in range(1, 3):
            card = self.work_card(self.invoke(invocation, lastUserInput=self.FAILURE_QUERY))
            self.assertIn("summary", card)
            self.assertEqual(card["files"][0]["path"], file.name)

    def test_pathless_file_uncertainty_is_compact_but_present_in_every_native_input(self):
        path, _ = self.expose_file_summary()
        file_state = "SELECT file_state FROM work_exposures WHERE conversation=? AND memory_id=?"
        binding = (self.conversation, self.memory)
        original = self.runtime.db.execute(file_state, binding).fetchone()[0]
        path.unlink()

        with patch.dict(self.runtime.config["work_memory"], {"max_context_chars": 128}):
            self.assertNotIn(self.memory, [item["memory_id"] for item in self.work_cards(self.invoke(1))])
        with patch.dict(self.runtime.config["work_memory"], {"max_context_chars": 380}):
            cards = [self.work_card(self.invoke(index)) for index in range(2, 80)]
        with patch.dict(self.runtime.config["work_memory"], {"max_context_chars": 330}):
            new_request = self.work_card(self.invoke(80, lastUserInput="Recheck the ledgerchecksum inputs"))

        card = cards[0]
        self.assertEqual(cards, [card] * 78)
        self.assertEqual(new_request, card)
        self.assertTrue(card["source_files_unverified"])
        self.assertTrue(card["read_required"])
        self.assertEqual(card["reference_role"], "source_update")
        self.assertEqual(card["title"], "关联文件无法核实，使用前核对范围和可用性")
        self.assertNotIn("file_version_changed", card)
        for field in ("files", "summary", "file_state_changed", "recheck"):
            self.assertNotIn(field, card)
        self.assertLess(len(encode(card)), 280)
        self.assertEqual(self.runtime.db.execute(file_state, binding).fetchone()[0], original)

    def test_visible_file_warning_and_a_new_provenance_risk_keep_details(self):
        path, event = self.expose_file_summary()
        path.unlink()
        with patch.dict(self.runtime.config["work_memory"], {"max_context_chars": 1200}):
            warning = self.work_card(self.invoke(1))
        self.assertEqual(warning["files"][0]["path"], path.name)
        self.assertTrue(warning["files"][0]["version_unverified"])
        self.assertTrue(warning["file_state_changed"])
        self.assertIn("recheck", warning)

        self.runtime.db.execute("UPDATE events SET payload=? WHERE id=?",
                                 (encode({"last_assistant_message": "The file source was corrected"}), event))
        with patch.dict(self.runtime.config["work_memory"], {"max_context_chars": 380}):
            corrected = self.work_card(self.invoke(2))
        self.assertTrue(corrected["source_changed"])
        self.assertTrue(corrected["read_required"])
        self.assertIn("recheck", corrected)
        self.assertNotIn("summary", corrected)

    def test_active_task_fault_lookup_keeps_the_prior_failure_summary(self):
        self.memory = self.observe_failure()["id"]
        self.runtime.task_update(self.project, self.conversation, self.FAILURE_QUERY,
                                 {"mode": "analysis"}, new_task=True)
        self.assertIn("summary", self.work_card(self.invoke(1, lastUserInput="continue")))
        self.assertNotIn("summary", self.work_card(self.invoke(2, lastUserInput="continue")))

        self.observe_failure(conversation="current", step=3, error="schema export fixture refused")
        pending = self.runtime.db.execute("SELECT 1 FROM context_faults WHERE project=? AND conversation=? "
                                         "AND state='pending'", (self.project, self.conversation)).fetchone()
        self.assertIsNotNone(pending)
        self.assertIn("summary", self.work_card(self.invoke(3, lastUserInput="continue")))


if __name__ == "__main__":
    unittest.main()
