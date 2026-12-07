"""Tool callbacks share storage while keeping separate evidence."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from agent_learning.runtime import ContractError, Runtime, clean, encode
from agent_learning.tool_event_input import SOURCE_FIELD, logical_payload


class ToolEventInputTests(unittest.TestCase):
    def setUp(self):
        area = TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.workspace = Path(area.name) / "workspace"
        self.workspace.mkdir()
        self.home = Path(area.name) / "home"
        self.runtime = Runtime(self.home, config={})
        self.addCleanup(self.runtime.close)
        self.project = self.runtime.project(self.workspace)
        self.conversation = "tool-input-test"
        self.tool_input = {"command": "python -m unittest tests.test_storage " + "样本 abc " * 70,
                           "api_key": "synthetic-secret"}

    def hook(self, kind, operation, args=None, *, exit_code=0):
        event = {"hook_event_name": kind, "cwd": str(self.workspace), "session_id": self.conversation,
                 "tool_name": "shell_command", "tool_use_id": operation}
        if args is not None:
            event["tool_input"] = args
        if kind == "PostToolUse":
            event["tool_response"] = {"exit_code": exit_code, "output": "tool observation"}
        self.runtime.handle_hook(event, context_delivery=False)

    def events(self):
        return [dict(row) for row in self.runtime.db.execute(
            "SELECT * FROM events WHERE project=? AND type IN ('PreToolUse','PostToolUse') ORDER BY rowid",
            (self.project,))]

    def post_payload(self, post, *, strict=True):
        return json.loads(logical_payload(self.runtime.db, self.project, post["id"], post["payload"], strict=strict))

    def test_storage_reduction_with_original_review_and_work_evidence(self):
        self.hook("PreToolUse", "legacy", self.tool_input)
        with patch("agent_learning.tool_event_input.compact_payload", side_effect=lambda db, text, *rest: text):
            self.hook("PostToolUse", "legacy", self.tool_input, exit_code=1)
        self.hook("PreToolUse", "compacted", self.tool_input)
        self.hook("PostToolUse", "compacted", self.tool_input, exit_code=1)
        _, ordinary, pre, post = self.events()
        self.assertEqual(json.loads(post["payload"])[SOURCE_FIELD], pre["id"])
        self.assertNotIn("tool_input", json.loads(post["payload"]))
        self.assertNotIn("synthetic-secret", pre["payload"])
        self.assertEqual(self.post_payload(post), json.loads(ordinary["payload"]))
        for field in ("outcome", "capture_digest", "business_digest", "tool_input_digest"):
            self.assertEqual(post[field], ordinary[field])
        self.assertLess(len(post["payload"].encode("utf-8")), len(ordinary["payload"].encode("utf-8")) // 2)
        packet_id = self.runtime.db.execute(
            "SELECT problem FROM problem_events WHERE event=? AND role='failure'", (post["id"],)).fetchone()[0]
        packet = self.runtime.review_packet(self.project, packet_id)
        recorded_post = next(e for e in packet["events"] if e["id"] == post["id"])
        self.assertEqual(recorded_post["payload"]["tool_input"], clean(self.tool_input))
        work_evidence = json.loads(self.runtime._work_evidence_text(self.project, [post["id"]]))
        self.assertEqual(json.loads(work_evidence["events"][0]["payload"])["tool_input"], clean(self.tool_input))
        changes = self.events()
        self.hook("PostToolUse", "compacted", self.tool_input, exit_code=1)
        self.assertEqual(self.events(), changes)

    def test_pre_retirement_marker_preserves_independent_post_input(self):
        self.hook("PreToolUse", "verify", self.tool_input)
        self.hook("PostToolUse", "verify", self.tool_input)
        pre, post = self.events()
        self.assertIn(SOURCE_FIELD, json.loads(post["payload"]))
        # Public correction cannot directly invalidate a Pre. Simulate a
        # retired source row to check the separate Post observation's read.
        self.runtime.db.execute("UPDATE events SET outcome='invalidated' WHERE id=?", (pre["id"],))
        self.assertEqual(self.events()[0]["outcome"], "invalidated")
        self.assertEqual(self.events()[1]["outcome"], "succeeded")
        self.assertEqual(self.post_payload(post)["tool_input"], clean(self.tool_input))

    def test_omitted_conflicting_late_and_clipped_inputs_are_not_shared(self):
        self.hook("PreToolUse", "omitted", self.tool_input)
        self.hook("PostToolUse", "omitted")
        self.hook("PreToolUse", "conflict", self.tool_input)
        self.hook("PostToolUse", "conflict", {**self.tool_input, "command": self.tool_input["command"] + " different"})
        self.hook("PostToolUse", "late", self.tool_input)
        self.hook("PreToolUse", "late", self.tool_input)
        self.runtime.config["event_max_chars"] = 500
        self.hook("PreToolUse", "clipped", self.tool_input)
        self.hook("PostToolUse", "clipped", self.tool_input)
        posts = [event for event in self.events() if event["type"] == "PostToolUse"]
        self.assertEqual(len(posts), 4)
        for event in posts:
            self.assertNotIn(SOURCE_FIELD, json.loads(event["payload"]))
        self.assertNotIn("tool_input", json.loads(posts[0]["payload"]))
        self.assertEqual(posts[1]["outcome"], "conflict")
        self.assertEqual(json.loads(posts[2]["payload"])["tool_input"], clean(self.tool_input))
        self.assertTrue(json.loads(posts[3]["payload"])["truncated"])

    def test_dangling_or_wrong_operation_reference_does_not_supply_input(self):
        self.hook("PreToolUse", "other", self.tool_input)
        self.hook("PreToolUse", "test", self.tool_input)
        self.hook("PostToolUse", "test", self.tool_input)
        unrelated, _, post = self.events()
        body = json.loads(post["payload"])
        self.assertIn(SOURCE_FIELD, body)
        body[SOURCE_FIELD] = unrelated["id"]
        post["payload"] = encode(body)
        self.runtime.db.execute("UPDATE events SET payload=? WHERE id=?", (post["payload"], post["id"]))
        with self.assertRaisesRegex(ContractError, "could not be verified"):
            self.post_payload(post)
        self.assertTrue(self.post_payload(post, strict=False)["truncated"])
        self.assertIsNone(self.post_payload(post, strict=False)["tool_input"])
        self.assertIsNone(self.runtime._recorded_tool_input(post))

    def test_schema26_rows_and_digests_survive_upgrade_without_backfill(self):
        self.hook("PreToolUse", "legacy", self.tool_input)
        with patch("agent_learning.tool_event_input.compact_payload", side_effect=lambda db, text, *rest: text):
            self.hook("PostToolUse", "legacy", self.tool_input)
        rows = self.events()
        self.runtime.db.execute("PRAGMA user_version=26")
        self.runtime.close()
        self.runtime = Runtime(self.home, config={})
        self.addCleanup(self.runtime.close)
        self.assertEqual(self.runtime.db.execute("PRAGMA user_version").fetchone()[0], 27)
        self.assertEqual(self.events(), rows)
        self.assertEqual(self.post_payload(rows[-1])["tool_input"], clean(self.tool_input))
