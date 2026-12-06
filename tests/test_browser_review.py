"""Real isolated HTTP checks for explicit browser approval."""
import contextlib
import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from agent_learning.knowledge_browser import make_browser_server
from agent_learning.runtime import Runtime
from agent_learning.runtime_storage import STORAGE_SCHEMA


class BrowserReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="alp-browser-review-")
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.workspace = root / "project"
        self.workspace.mkdir()
        self.home = root / "home"
        self.runtime = Runtime(self.home, config={})
        self.addCleanup(self.runtime.close)
        self.project = self.runtime.project(self.workspace)
        self.runtime.task_update(self.project, "chat", "Review observable project facts")
        self.server = make_browser_server(self.home / "runtime.sqlite3", self.project,
                                          review=True, language="en")
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop)

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(3)

    def request(self, path, body=None, *, headers=None, method=None):
        supplied = {"Authorization": "Bearer " + self.server.access_token,
                    "X-Review-Token": self.server.review_token,
                    "Origin": self.server.origin, "Content-Type": "application/json"}
        supplied.update(headers or {})
        supplied = {k: v for k, v in supplied.items() if v is not None}
        data = json.dumps(body) if body is not None else None
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=5)
        try:
            connection.request(method or ("POST" if body is not None else "GET"), path, data, supplied)
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    def candidate(self, title="Observable fact"):
        problem = self.runtime.feedback(self.project, "chat", title, category="project")
        refs = [row[0] for row in self.runtime.db.execute(
            "SELECT event FROM problem_events WHERE problem=?", (problem["id"],))]
        return self.runtime.submit_candidate(self.project, problem_id=problem["id"],
            problem_revision=problem["revision"], title=title, content="Only the cited text is known.",
            category="project", knowledge_kind="fact", applicability="This project and source version",
            limitations="Reported historical text, no behavior verification.", evidence_refs=refs,
            validation_level="reported")["candidate_id"]

    def prepare(self, identities, action="approve"):
        code, response = self.request("/api/review/prepare", {"candidate_ids": identities, "action": action})
        self.assertEqual(code, 200, response)
        return response

    def test_session_and_candidates_are_readable_without_write_capability(self):
        identity = self.candidate()
        code, session = self.request("/api/session", headers={"X-Review-Token": None})
        self.assertEqual(code, 200)
        self.assertTrue(session["review_enabled"])
        self.assertEqual(session["language"], "en")
        self.assertNotIn(self.server.review_token, json.dumps(session))
        code, items = self.request("/api/candidates", headers={"X-Review-Token": None})
        self.assertEqual(code, 200, items)
        self.assertEqual(items["items"][0]["candidate_id"], identity)
        code, detail = self.request("/api/candidate?candidate_id=" + identity)
        self.assertEqual(code, 200, detail)
        self.assertIn("Only the cited text", detail["field"]["text"])
        self.assertTrue(detail["evidence"]["items"])

    def test_read_key_alone_or_cross_origin_cannot_write(self):
        identity = self.candidate()
        for headers in ({"X-Review-Token": None}, {"X-Review-Token": "wrong"},
                        {"Origin": None}, {"Origin": "http://evil.example"},
                        {"Authorization": "Bearer wrong"}):
            with self.subTest(headers=headers):
                status, _ = self.request("/api/review/prepare",
                    {"candidate_ids": [identity], "action": "approve"}, headers=headers)
                self.assertEqual(status, 403)
        self.assertEqual(self.runtime.db.execute("SELECT COUNT(*) FROM active").fetchone()[0], 0)

    def test_timeline_correction_requires_review_capability_scope_confirmation_and_current_capture(self):
        event = self.runtime.record_event(self.project, "chat", "Stop", {"last_assistant_message": "Original report"},
                                          outcome="reported", capture_digest="a" * 64)
        outside = self.workspace.parent / "outside"
        outside.mkdir()
        other = self.runtime.project(outside)
        foreign = self.runtime.record_event(other, "elsewhere", "Stop", {}, outcome="reported")
        authority = self.runtime.record_event(self.project, "chat", "ExecutionApproval", {}, outcome="reported",
                                              capture_digest="a" * 64)
        target = "/api/review/invalidate-event"
        body = {"event_id": event["id"], "reason": "Incorrect attribution", "confirmed": True,
                "expected_capture_digest": "a" * 64}
        code, session = self.request("/api/session")
        self.assertEqual(code, 200, session)
        self.assertTrue(session["event_correction_enabled"])
        code, data = self.request("/api/events")
        self.assertEqual(code, 200, data)
        item = next(row for row in data["items"] if row["id"] == event["id"])
        self.assertEqual((item["can_correct"], item["capture_digest"]), (True, "a" * 64))
        self.assertFalse(any(row.get("can_correct") for row in data["items"] if row["type"] == "TaskUpdate"))

        for headers in ({"X-Review-Token": None}, {"Origin": None}, {"Origin": "http://outside.example"}):
            with self.subTest(headers=headers):
                self.assertEqual(self.request(target, body, headers=headers)[0], 403)
        with patch.object(self.server, "review_enabled", False):
            self.assertEqual(self.request(target, body)[0], 405)
        rejected = (
            ({**body, "confirmed": False}, 400),
            ({**body, "reason": ""}, 400),
            ({**body, "project": other}, 400),
            ({**body, "expected_capture_digest": "b" * 64}, 400),
            ({key: value for key, value in body.items() if key != "expected_capture_digest"}, 400),
            ({**body, "event_id": authority["id"]}, 400),
            ({**body, "event_id": foreign["id"]}, 404),
        )
        with patch.object(Runtime, "__init__", side_effect=AssertionError("rejected request started Runtime")):
            for request_body, status in rejected:
                with self.subTest(body=request_body):
                    self.assertEqual(self.request(target, request_body)[0], status)
        self.assertEqual(self.runtime.db.execute("SELECT COUNT(*) FROM event_invalidations").fetchone()[0], 0)
        with patch("agent_learning.admin.subprocess.Popen") as model:
            code, receipt = self.request(target, body)
            self.assertEqual(code, 200, receipt)
            self.assertEqual((receipt["event_id"], receipt["project"], receipt["status"], receipt["replayed"]),
                             (event["id"], self.project, "invalidated", False))
            self.assertEqual(self.request(target, body), (200, {**receipt, "replayed": True}))
            model.assert_not_called()
        code, updated = self.request("/api/events")
        self.assertEqual(code, 200, updated)
        invalidated = next(row for row in updated["items"] if row["id"] == event["id"])
        self.assertEqual(invalidated["outcome"], "invalidated")
        self.assertNotIn("can_correct", invalidated)
        self.assertEqual(self.runtime.db.execute("SELECT outcome FROM events WHERE id=?", (foreign["id"],)).fetchone()[0],
                         "reported")

    def test_timeline_correction_requires_an_upgraded_database_and_supports_legacy_digests(self):
        event = self.runtime.record_event(self.project, "chat", "Stop", {}, outcome="reported")
        self.runtime.db.execute("UPDATE events SET capture_digest=NULL WHERE project=? AND id=?",
                                (self.project, event["id"]))
        target = "/api/review/invalidate-event"
        body = {"event_id": event["id"], "reason": "Incorrect observation", "confirmed": True}
        self.runtime.db.execute(f"PRAGMA user_version={STORAGE_SCHEMA - 1}")
        try:
            with patch.object(Runtime, "__init__", side_effect=AssertionError("browser attempted a migration")):
                code, error = self.request(target, body)
            self.assertEqual(code, 400, error)
            self.assertIn("explicitly upgraded", error["error"])
            self.assertEqual(self.runtime.db.execute("PRAGMA user_version").fetchone()[0], STORAGE_SCHEMA - 1)
        finally:
            self.runtime.db.execute(f"PRAGMA user_version={STORAGE_SCHEMA}")
        code, receipt = self.request(target, body)
        self.assertEqual(code, 200, receipt)
        self.assertEqual(receipt["status"], "invalidated")

    def test_correction_receipt_updates_only_requested_current_project_cards(self):
        provider = self.runtime.record_event(self.project, "chat", "AntigravityPublicResponse", {}, outcome="reported")
        stop = self.runtime.record_event(self.project, "chat", "Stop",
            {"proven_public_response_event": provider["id"]}, outcome="reported")
        hidden_segment = self.runtime.record_event(self.project, "chat", "PublicMessageSegment",
            {"public_message_id": stop["id"]}, outcome="reported")
        unaffected = self.runtime.record_event(self.project, "chat", "Stop", {}, outcome="reported")
        foreign = self.runtime.project(self.workspace.parent)
        external = self.runtime.record_event(foreign, "foreign-chat", "Stop", {}, outcome="reported")
        self.runtime.invalidate_event(foreign, external["id"], "Independent correction")
        route = "/api/review/invalidate-event"
        body = {"event_id": provider["id"], "reason": "Misattributed reply", "confirmed": True,
                "expected_capture_digest": provider["capture_digest"]}
        for invalid in ("not an array", [{"id": stop["id"]}], [stop["id"]] * 201):
            self.assertEqual(self.request(route, {**body, "visible_event_ids": invalid})[0], 400)
        self.assertEqual(self.runtime.db.execute("SELECT COUNT(*) FROM event_invalidations WHERE project=?",
                                                  (self.project,)).fetchone()[0], 0)
        visible = [provider["id"], stop["id"], unaffected["id"], external["id"]]
        code, receipt = self.request(route, {**body, "visible_event_ids": visible})
        self.assertEqual(code, 200, receipt)
        self.assertCountEqual(receipt["invalidated_event_ids"], [provider["id"], stop["id"]])
        self.assertEqual(self.runtime.db.execute("SELECT outcome FROM events WHERE id=?",
                                                  (hidden_segment["id"],)).fetchone()[0], "invalidated")
        self.assertEqual(self.request(route, {**body, "visible_event_ids": visible}),
                         (200, {**receipt, "replayed": True}))

    def test_batch_publication_and_replay_do_not_invoke_models(self):
        identities = [self.candidate("First fact"), self.candidate("Second fact")]
        with patch("agent_learning.admin.subprocess.Popen") as model:
            preview = self.prepare(identities)
            self.assertTrue(preview["plan"]["ready"])
            self.assertEqual(self.runtime.db.execute("SELECT COUNT(*) FROM active").fetchone()[0], 0)
            body = {"plan_id": preview["plan_id"], "request_id": "http-test-once"}
            first = self.request("/api/review/commit", body)
            second = self.request("/api/review/commit", body)
        model.assert_not_called()
        self.assertEqual(first[0], 200, first)
        self.assertEqual(first, second)
        self.assertEqual(len(first[1]["results"]), 2)
        self.assertEqual(self.runtime.db.execute("SELECT COUNT(*) FROM active").fetchone()[0], 2)

    def test_preview_cannot_be_replaced_by_client_or_reused_after_change(self):
        identity = self.candidate()
        preview = self.prepare([identity])
        self.runtime.db.execute("UPDATE candidates SET status='deferred' WHERE id=?", (identity,))
        code, _ = self.request("/api/review/commit", {"plan_id": preview["plan_id"], "request_id": "changed"})
        self.assertEqual(code, 400)
        code, _ = self.request("/api/review/commit", {"plan": preview["plan"], "request_id": "forged"})
        self.assertEqual(code, 400)
        self.assertEqual(self.runtime.db.execute("SELECT COUNT(*) FROM active").fetchone()[0], 0)

    def test_reject_and_defer_are_explicit_nonpublication_decisions(self):
        for action, expected in (("defer", "deferred"), ("reject", "rejected")):
            identity = self.candidate(action)
            preview = self.prepare([identity], action)
            code, result = self.request("/api/review/commit",
                {"plan_id": preview["plan_id"], "request_id": action})
            self.assertEqual(code, 200, result)
            self.assertEqual(result["results"][0]["status"], expected)
        self.assertEqual(self.runtime.db.execute("SELECT COUNT(*) FROM active").fetchone()[0], 0)

    def test_durable_receipt_can_resolve_an_unknown_http_result(self):
        identity = self.candidate()
        preview = self.prepare([identity])
        code, empty = self.request("/api/review-receipt?request_id=lost-response")
        self.assertEqual((code, empty), (200, {"found": False}))
        code, result = self.request("/api/review/commit",
            {"plan_id": preview["plan_id"], "request_id": "lost-response"})
        self.assertEqual(code, 200, result)
        self.server.review_plans.clear()
        code, receipt = self.request("/api/review-receipt?request_id=lost-response")
        self.assertEqual(code, 200, receipt)
        self.assertEqual(receipt["plan_digest"], preview["plan"]["plan_digest"])
        self.assertEqual(receipt["response"], result)

    def test_invalid_action_is_a_bounded_client_error(self):
        identity = self.candidate()
        code, _ = self.request("/api/review/prepare", {"candidate_ids": [identity], "action": []})
        self.assertEqual(code, 400)
        code, _ = self.request("/api/review/prepare", {"candidate_ids": [identity], "action": "approve"},
                               headers={"Content-Type": "text/plain"})
        self.assertEqual(code, 400)

    def test_expired_or_missing_candidate_and_oversized_selection(self):
        identity = self.candidate()
        preview = self.prepare([identity])
        self.server.review_plans[preview["plan_id"]]["deadline"] = 0
        code, _ = self.request("/api/review/commit", {"plan_id": preview["plan_id"], "request_id": "expired"})
        self.assertEqual(code, 400)
        code, _ = self.request("/api/review/prepare", {"candidate_ids": ["absent"], "action": "approve"})
        self.assertEqual(code, 404)
        code, _ = self.request("/api/review/prepare", {"candidate_ids": [identity] * 21, "action": "approve"})
        self.assertEqual(code, 400)

    def test_read_only_server_still_refuses_all_writes(self):
        server = make_browser_server(self.home / "runtime.sqlite3", self.project)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        connection = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
        try:
            connection.request("POST", "/api/review/prepare", "{}", {"Content-Type": "application/json"})
            response = connection.getresponse()
            self.assertEqual(response.status, 405)
            response.read()
        finally:
            connection.close()
            server.shutdown()
            server.server_close()
            thread.join(3)
