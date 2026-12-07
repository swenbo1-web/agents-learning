"""Prove paired parameter accounting against synthetic SQLite event rows."""

import sqlite3
import unittest

from agent_learning.runtime import digest, encode
from agent_learning.storage_tool_sample import sample_tool_parameters
from agent_learning.tool_event_input import SOURCE_FIELD


class StorageToolSampleTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE events(project TEXT, conversation TEXT, operation TEXT, created REAL,
                agent TEXT, assignment_id TEXT, task_id TEXT, task_revision INTEGER,
                task_write_version INTEGER, execution_epoch INTEGER, outcome TEXT, payload TEXT, type TEXT,
                id TEXT PRIMARY KEY, tool_input_digest TEXT);
            CREATE INDEX events_project_type ON events(project,type);
            CREATE INDEX events_operation ON events(project,operation);
            CREATE TABLE operations(project TEXT, conversation TEXT, id TEXT, agent TEXT,
                host_epoch INTEGER, tool_name TEXT, conflict INTEGER, decision TEXT, PRIMARY KEY(project,id));
        """)

    def bind(self, operation, *, project="p", conversation="c", agent=None, epoch=8,
             name="tool", conflict=0, decision="allowed"):
        self.db.execute("INSERT INTO operations VALUES(?,?,?,?,?,?,?,?)",
                        (project, conversation, operation, agent, epoch, name, conflict, decision))

    def event(self, operation, kind, value=None, *, project="p", conversation="c", agent=None,
              epoch=8, name="tool", time=None, task_version=None, outcome="succeeded", extra=None, text=None,
              identity=None, input_digest=None):
        body = {"tool_name": name, "host_epoch": epoch, **(extra or {})}
        if value is not None:
            body["tool_input"] = value
        stored = encode(body) if text is None else text
        clock = self.db.total_changes if time is None else time
        self.db.execute("INSERT INTO events VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (project, conversation, operation, clock, agent, None, None, None,
                         task_version, None, outcome, stored, kind + "ToolUse",
                         identity or f"event-{self.db.total_changes}", input_digest))
        return len(stored.encode("utf-8"))

    def sample(self, *, project="p", limit=800):
        self.db.execute("PRAGMA query_only=ON")
        changes = self.db.total_changes
        try:
            result = sample_tool_parameters(self.db, project, limit)
        finally:
            self.db.execute("PRAGMA query_only=OFF")
        self.assertEqual(self.db.total_changes, changes)
        return result

    def test_exact_utf8_parameters_and_distinct_results(self):
        self.bind("one")
        params = {"target": "测试/文档.txt", "enabled": True}
        first_bytes = self.event("one", "Pre", params)
        second_bytes = self.event("one", "Post", params, extra={"tool_response": {"exit_code": 0}})

        sample = self.sample()
        self.assertEqual(sample, {"status": "ok", "sampled_post": 1, "paired": 1,
                                 "equal_input_pairs": 1, "repeated_input_bytes": len(encode(params).encode("utf-8")),
                                 "paired_payload_bytes": first_bytes + second_bytes,
                                 "reused_input_pairs": 0, "saved_input_bytes": 0})
        self.assertNotIn("文档", str(sample))
        self.assertEqual(self.sample(), sample)

    def test_verified_reuse_counts_net_bytes_and_excludes_broken_references(self):
        params = {"path": "项目/" + "样" * 200}
        pre_id = "recorded-input"
        self.bind("reused")
        self.bind("broken")
        before = self.event("reused", "Pre", params, identity=pre_id, input_digest=digest(params),
                            extra={"control_decision": {"decision": "observed"}})
        result = {"tool_response": {"exit_code": 0}, "truncated": True}
        after = self.event("reused", "Post", input_digest=digest(params),
                           extra={SOURCE_FIELD: pre_id, **result})
        self.event("broken", "Pre", params, identity="broken-input", input_digest=digest(params),
                   extra={"control_decision": {"decision": "observed"}})
        self.event("broken", "Post", input_digest=digest("different physical bytes"),
                   extra={SOURCE_FIELD: "broken-input"})
        hydrated = encode({"tool_name": "tool", "host_epoch": 8, "tool_input": params, **result})
        sample = self.sample()
        self.assertEqual(1, sample["reused_input_pairs"])
        self.assertEqual(len(hydrated.encode("utf-8")) - after, sample["saved_input_bytes"])
        self.assertEqual(0, sample["equal_input_pairs"])
        self.assertEqual(0, sample["repeated_input_bytes"])
        self.assertGreater(sample["paired_payload_bytes"], before + after)

    def test_isolation_and_earlier_receipt_boundary(self):
        for operation in ("other_project", "other_chat", "other_agent", "old_epoch", "late", "revision"):
            self.bind(operation)
        self.event("other_project", "Pre", {}, project="other")
        self.event("other_chat", "Pre", {}, conversation="different")
        self.event("other_agent", "Pre", {}, agent="worker")
        self.event("old_epoch", "Pre", {}, epoch=7)
        self.event("revision", "Pre", {}, task_version=3)
        for operation in ("other_project", "other_chat", "other_agent", "old_epoch", "late", "revision"):
            self.event(operation, "Post", {}, task_version=4 if operation == "revision" else None)
        self.event("late", "Pre", {}, time=0)
        self.event("orphan", "Post", {})
        self.event("other_project", "Post", {}, project="other")

        sample = self.sample()
        self.assertEqual(sample["sampled_post"], 7)
        self.assertEqual(sample["paired"], 0)
        self.assertEqual(sample["paired_payload_bytes"], 0)
        self.assertEqual(sample["repeated_input_bytes"], 0)

    def test_ambiguous_callbacks_cannot_borrow_an_earlier_repeat(self):
        self.bind("conflict", conflict=1)
        self.bind("replay")
        self.bind("obsolete")
        self.bind("different_name")
        for operation in ("conflict", "replay", "obsolete", "different_name"):
            self.event(operation, "Pre", ["same"])
            if operation == "replay":
                self.event(operation, "Pre", ["same"], outcome="denied")
            self.event(operation, "Post", ["same"],
                       name="another" if operation == "different_name" else "tool",
                       extra={"account_context_changed": True} if operation == "obsolete" else None)
        self.assertEqual(self.sample()["paired"], 0)

    def test_changed_or_incomplete_parameters_are_not_equal(self):
        operations = {
            "changed": ({"a": 1}, {"a": 2}),
            "omitted": ({"a": 1}, None),
            "nested_projection": ({"input": {"truncated_fields": 1}}, {"input": {"truncated_fields": 1}}),
            "malformed": ({"a": 1}, {"a": 1}),
            "noncanonical": ({"a": 1}, {"a": 1}),
        }
        for operation, (before, after) in operations.items():
            self.bind(operation)
            self.event(operation, "Pre", before)
            text = ('{"host_epoch":8,"tool_input":{"a":1},"tool_name":"tool","result":NaN}' if operation == "malformed" else
                    '{"tool_name":"tool", "host_epoch":8,"tool_input":{"a":1}}' if operation == "noncanonical" else None)
            self.event(operation, "Post", after, text=text)
        sample = self.sample()
        self.assertEqual(sample["sampled_post"], 5)
        self.assertEqual(sample["paired"], 4)
        self.assertEqual(sample["equal_input_pairs"], 0)
        self.assertEqual(sample["repeated_input_bytes"], 0)

    def test_bounded_stored_order_and_zero_limit(self):
        self.bind("earlier")
        self.event("earlier", "Pre", {"a": 1}, time=100)
        self.event("earlier", "Post", {"a": 1}, time=100)
        self.event("unpaired", "Post", {}, time=50)
        self.assertEqual(self.sample(limit=1)["sampled_post"], 1)
        self.assertEqual(self.sample(limit=1)["paired"], 0)
        self.assertEqual(self.sample(limit=2)["equal_input_pairs"], 1)
        self.assertEqual(self.sample(limit=0)["sampled_post"], 0)
        self.assertEqual(self.sample(project="unregistered")["status"], "ok")
        for limit in (-1, 2001, True, 1.5):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                self.sample(limit=limit)

    def test_missing_schema_and_timeout_are_distinct(self):
        self.db.execute("DROP INDEX events_operation")
        self.assertEqual(self.sample(), {"status": "unavailable", "reason": "schema_unavailable"})
        self.db.execute("CREATE INDEX events_operation ON events(project,operation)")
        self.db.set_progress_handler(lambda: 1, 1)
        try:
            with self.assertRaisesRegex(sqlite3.OperationalError, "interrupted"):
                sample_tool_parameters(self.db, "p", 1)
        finally:
            self.db.set_progress_handler(None, 0)
