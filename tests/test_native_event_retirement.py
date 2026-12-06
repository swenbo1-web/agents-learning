"""Semantic callback replays must not recreate retired evidence."""
from contextlib import closing
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import uuid

from agent_learning.dsh import DshAdapter
from agent_learning.event_capture import prepare_event
from agent_learning.runtime import Runtime, digest, encode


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
        self.runtime.config["event_max_chars"] = 128
        response = {"exit_code": 9, "stderr": "broken " * 1000}
        tool = {"tool_use_id": "verified", "tool_name": "exec_command", "turn_id": "turn-1"}
        arguments = {"command": "synthetic command"}
        self.hook("PreToolUse", **tool, tool_input=arguments)
        self.hook("PostToolUse", **tool, tool_response=response, tool_input=arguments)
        original, = self.rows("PostToolUse")
        payload = json.loads(original["payload"])
        self.assertTrue(payload["truncated"])
        self.assertEqual(len(payload["_native"]), 22)
        self.runtime.invalidate_event(self.project, original["id"], "wrong recorded result")
        self.assertTrue(self.hook("PostToolUse", **tool, tool_response=response,
                                  tool_input=arguments)["event_invalidated"])
        self.assertTrue(self.hook("PostToolUse", **{**tool, "turn_id": "turn-1-enriched"},
                                  tool_response={"exitCode": 9, "stderr": response["stderr"]})["event_invalidated"])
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

    def test_codex_post_status_alias_replayed_from_complete_or_clipped_evidence(self):
        text = "RetiredFalseToolResult " * 30
        original_response = {"exit_code": 17, "is_error": True, "stderr": text}
        alias = {"exitCode": 17, "isError": True, "stderr": text}
        for budget, legacy, suffix in ((128, False, "small"), (300, True, "old"), (6000, False, "large")):
            with self.subTest(budget=budget, legacy=legacy):
                self.runtime.config["event_max_chars"] = budget
                tool = {"tool_use_id": suffix, "tool_name": "exec_command", "turn_id": "turn-1"}
                self.hook("PostToolUse", **tool, tool_response=original_response)
                original = self.rows("PostToolUse")[-1]
                if legacy:
                    payload = json.loads(original["payload"])
                    self.assertIn("_native", payload)
                    payload["_native"] = digest(["PostToolUse", self.runtime.session_epoch(), original_response])[:32]
                    self.runtime.db.execute("UPDATE events SET payload=? WHERE id=?", (encode(payload), original["id"]))
                self.runtime.invalidate_event(self.project, original["id"], "wrong terminal output")
                self.assertTrue(self.hook("PostToolUse", **tool, tool_response=alias)["event_invalidated"])
                self.assertTrue(self.hook("PostToolUse", **tool,
                                          tool_response={**original_response, **alias})["event_invalidated"])
                before = len(self.rows("PostToolUse"))
                # Neither a contradicting alias nor a changed business field proves a replay.
                self.hook("PostToolUse", **tool, tool_response={**alias, "exit_code": 18})
                self.hook("PostToolUse", **tool, tool_response={**alias, "stderr": "Other output"})
                self.hook("PostToolUse", **tool, tool_response={**alias, "result": "Other detail"})
                self.hook("PostToolUse", **{**tool, "tool_use_id": suffix + "-other"}, tool_response=alias)
                self.assertEqual(len(self.rows("PostToolUse")), before + 4)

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

    def test_dsh_same_failure_in_both_native_result_forms_stays_retired(self):
        with closing(Runtime(self.root / "dsh-home", config={"event_max_chars": 128}, host="dsh")) as dsh:
            project = dsh.project(self.workspace)
            adapter = DshAdapter(dsh, self.workspace)
            identity = {"sessionId": "native", "dsh_bridge_instance": uuid.uuid4().hex}
            start = adapter.handle("SessionStart", {**identity, "source": "resume"})
            native = {**identity, "dsh_trajectory": start["dsh_trajectory"], "turn": 1, "name": "pwsh"}
            text = "Synthetic failure evidence " * 35
            failed = {"exitCode": 17, "output": text}
            wrapped = {"isError": True, "exit_code": 17, "error": {"message": text}}

            def post(call_id, body):
                receipt = str(uuid.uuid4())
                response = adapter.handle("PostToolUse", {**native, "callId": call_id, "result": body,
                                                           "dsh_capture_id": receipt})
                self.assertEqual(response.get("dsh_capture_ack"), receipt)

            for old, new, call, budget in ((failed, wrapped, "raw", 128), (wrapped, failed, "wrapper", 300)):
                dsh.config["event_max_chars"] = budget
                post(call, old)
                original = self.rows("PostToolUse", dsh)[-1]
                payload = json.loads(original["payload"])
                # Approximate a 5cbc666 clipped row without altering its complete capture digest.
                if budget == 300:
                    self.assertIn("_native", payload)
                    normalized = adapter._normalize_tool_response("pwsh", {}, {"result": old})
                    payload["_native"] = digest(["PostToolUse", dsh.session_epoch(), normalized])[:32]
                    dsh.db.execute("UPDATE events SET payload=? WHERE id=?", (encode(payload), original["id"]))
                dsh.invalidate_event(project, original["id"], "false terminal evidence")
                before = len(self.rows("PostToolUse", dsh))
                post(call, new)
                self.assertEqual(len(self.rows("PostToolUse", dsh)), before)
                post(call, {**wrapped, "error": {"message": text, "info": {"code": "different"}}})
                self.assertEqual(len(self.rows("PostToolUse", dsh)), before + 1)
            post("new-operation", failed)
            self.assertEqual([row["outcome"] for row in self.rows("PostToolUse", dsh)],
                             ["invalidated", "failed", "invalidated", "failed", "failed"])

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
