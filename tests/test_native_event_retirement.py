"""Semantic callback replays must not recreate retired evidence."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import uuid

from agent_learning.dsh import DshAdapter
from agent_learning.event_capture import prepare_event
from agent_learning.runtime import Runtime, encode


class NativeEventRetirementTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory(prefix="retired-hook-")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.runtime = Runtime(self.root / "home", config={})
        self.addCleanup(self.runtime.close)
        self.project = self.runtime.project(self.workspace)

    def hook(self, kind, session="chat", **parts):
        observation = {}
        self.runtime.handle_hook({"hook_event_name": kind, "cwd": str(self.workspace),
                                  "session_id": session, **parts}, _context_outcome=observation)
        return observation

    def rows(self, kind, runtime=None):
        runtime = runtime or self.runtime
        return runtime.db.execute("SELECT * FROM events WHERE project=? AND type=? ORDER BY rowid",
                                  (self.project, kind)).fetchall()

    def test_same_tool_result_with_enrichment_stays_retired(self):
        # The full original result is not recoverable from the clipped view.
        response = {"exit_code": 9, "stderr": "broken " * 1000}
        tool = {"tool_use_id": "verified", "tool_name": "exec_command", "turn_id": "turn-1"}
        arguments = {"command": "synthetic command"}
        self.hook("PreToolUse", **tool, tool_input=arguments)
        self.hook("PostToolUse", **tool, tool_response=response)
        original, = self.rows("PostToolUse")
        self.assertTrue(json.loads(original["payload"])["truncated"])
        self.runtime.invalidate_event(self.project, original["id"], "wrong recorded result")
        self.assertTrue(self.hook("PostToolUse", **tool, tool_response=response,
                                  tool_input=arguments)["event_invalidated"])
        self.assertTrue(self.hook("PostToolUse", **{**tool, "turn_id": "turn-1-enriched"}, tool_response=response,
                                  tool_input=arguments)["event_invalidated"])
        # A different complete response still follows the normal operation path.
        self.hook("PostToolUse", **tool, tool_response={"exit_code": 9, "stderr": "different failure"},
                  tool_input=arguments)
        self.hook("PostToolUse", **{**tool, "tool_use_id": "another"}, tool_response=response)
        self.assertEqual([row["outcome"] for row in self.rows("PostToolUse")],
                         ["invalidated", "failed", "failed"])
        faults = dict(self.runtime.db.execute("SELECT source_event_id,state FROM context_faults"))
        self.assertNotIn(faults.get(original["id"]), {"pending", "ready"})

    def test_same_native_turn_stays_retired_but_other_scopes_and_turns_work(self):
        self.hook("Stop", turn_id="turn-1", last_assistant_message="Misrecorded result.")
        original, = self.rows("Stop")
        self.runtime.invalidate_event(self.project, original["id"], "wrong public response")
        altered = {"turn_id": "turn-1", "last_assistant_message": "Misrecorded result!"}
        self.assertTrue(self.hook("Stop", **altered)["event_invalidated"])
        self.hook("Stop", **{**altered, "turn_id": "turn-2"})
        self.hook("Stop", session="other-chat", **altered)
        self.hook("Stop", agent_id="child", **altered)

        self.runtime.account_changed("synthetic-account-switch")
        self.hook("Stop", **altered)
        stops = self.rows("Stop")
        self.assertEqual(len(stops), 5)
        self.assertEqual([row["outcome"] for row in stops], ["invalidated", "reported", "reported", "reported", "reported"])

    def test_small_projection_retains_turn_fingerprint_and_legacy_exact_replay(self):
        self.runtime.config["event_max_chars"] = 128
        turn = "long-native-turn-" + "a" * 170
        body = "Long public response. " * 80
        capture = {"turn_id": turn, "last_assistant_message": body}
        self.hook("Stop", **capture)
        original, = self.rows("Stop")
        payload = json.loads(original["payload"])
        self.assertEqual(len(payload["_native"]), 32)
        self.assertNotEqual(payload.get("turn_id"), turn)
        self.assertLessEqual(len(original["payload"]), 128)
        self.hook("Stop", **capture)
        self.assertEqual(len(self.rows("Stop")), 1)

        # Simulate a historical on-disk projection of the same active event.
        old_text, _ = prepare_event({**capture, "agent_identity_known": False,
                                    "host_epoch": self.runtime.session_epoch()}, 128)
        self.runtime.db.execute("UPDATE events SET payload=? WHERE id=?", (old_text, original["id"]))
        self.hook("Stop", **capture)
        self.assertEqual(len(self.rows("Stop")), 1)
        self.assertEqual(self.rows("Stop")[0]["capture_digest"], original["capture_digest"])
        self.runtime.db.execute("UPDATE events SET payload=? WHERE id=?", (original["payload"], original["id"]))
        self.runtime.invalidate_event(self.project, original["id"], "wrong public capture")
        self.assertTrue(self.hook("Stop", **{**capture, "last_assistant_message": body + "!"})["event_invalidated"])
        self.assertEqual(len(self.rows("Stop")), 1)

    def test_dsh_new_envelope_cannot_replay_retired_tool_or_turn(self):
        dsh = Runtime(self.root / "home", config={}, host="dsh")
        self.addCleanup(dsh.close)
        adapter = DshAdapter(dsh, self.workspace)
        identity = {"sessionId": "native", "dsh_bridge_instance": uuid.uuid4().hex}
        start = adapter.handle("SessionStart", {**identity, "source": "resume"})
        native = {**identity, "dsh_trajectory": start["dsh_trajectory"], "turn": 1}

        def observe(kind, raw):
            receipt = str(uuid.uuid4())
            result = adapter.handle(kind, {**raw, "dsh_capture_id": receipt})
            self.assertEqual(result.get("dsh_capture_ack"), receipt)

        tool = {"callId": "native-tool", "name": "pwsh"}
        args = {"command": "synthetic work"}
        adapter.handle("PreToolUse", {**native, **tool, "arguments": args})
        post = {**native, **tool, "result": {"exit_code": 5, "output": "synthetic failure"}}
        observe("PostToolUse", post)
        wrong_tool, = self.rows("PostToolUse", dsh)
        dsh.invalidate_event(self.project, wrong_tool["id"], "wrong tool result")
        observe("PostToolUse", {**post, "arguments": args})
        observe("PostToolUse", {**post, "callId": "unrelated-tool"})

        original_stop = {**native, "last_assistant_message": "False recorded summary."}
        observe("Stop", original_stop)
        wrong_stop, = self.rows("Stop", dsh)
        dsh.invalidate_event(self.project, wrong_stop["id"], "wrong delivery")
        observe("Stop", {**original_stop, "last_assistant_message": "False recorded summary!"})
        observe("Stop", {**original_stop, "turn": 2, "last_assistant_message": "New observed delivery."})
        self.assertEqual([row["outcome"] for row in self.rows("PostToolUse", dsh)], ["invalidated", "failed"])
        self.assertEqual([row["outcome"] for row in self.rows("Stop", dsh)], ["invalidated", "reported"])

    def test_cascade_parses_scoped_evidence_once(self):
        db = self.runtime.db
        root = self.runtime.record_event(self.project, "chat", "AntigravityPublicResponse", {"text": "bad"})
        other_project = self.runtime.project(self.root)
        sources = []
        parent = root["id"]
        for index in range(80):
            ident = f"child-{index}"
            sources.append((ident, self.project, "chat", "PublicMessageSegment", "reported",
                            encode({"public_message_id": parent}), index))
            parent = ident
        unrelated = [(f"independent-{index}", self.project, "chat", "Stop", "reported", "{}", index)
                     for index in range(2400)]
        scoped_out = [("outside-chat", self.project, "other-chat"), ("outside-project", other_project, "chat")]
        unrelated.extend((ident, project, conversation, "Stop", "reported",
                          encode({"proven_public_response_event": root["id"]}), 0)
                         for ident, project, conversation in scoped_out)
        with self.runtime.transaction():
            db.executemany("INSERT INTO events(id,project,conversation,type,outcome,payload,created) "
                           "VALUES(?,?,?,?,?,?,?)", [*sources, *unrelated])
        ticks = 0

        def limit_work():
            nonlocal ticks
            ticks += 1
            return ticks > 500

        db.set_progress_handler(limit_work, 1000)
        try:
            self.runtime.invalidate_event(self.project, root["id"], "wrong response source")
        finally:
            db.set_progress_handler(None, 0)
        count, root_count = db.execute("SELECT COUNT(*),COUNT(DISTINCT root_event_id) FROM event_invalidations").fetchone()
        self.assertEqual((count, root_count), (81, 1))
        self.assertEqual(db.execute("SELECT COUNT(*) FROM events WHERE outcome='reported'").fetchone()[0], 2402)


if __name__ == "__main__":
    unittest.main()
