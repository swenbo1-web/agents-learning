"""Quality reporting runs on query-only connections to isolated synthetic data."""
import json
import sqlite3
import time
import unittest
from unittest.mock import patch

from agent_learning import quality_report
from tests import test_knowledge_health as fixtures


class ProjectQualityTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.KnowledgeHealthTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.db, self.p = self.f.r.db, self.f.p
        self.db.execute("INSERT INTO projects(id) VALUES('other')")
        self.reader = sqlite3.connect((self.f.home / "runtime.sqlite3").as_uri() + "?mode=ro", uri=True)
        self.addCleanup(self.reader.close)
        self.reader.execute("PRAGMA query_only=ON")
        self.now = time.time()

    def inspect(self):
        before = self.reader.in_transaction
        result = quality_report.project_quality(self.reader, self.p, now=self.now)
        self.assertEqual(self.reader.in_transaction, before)
        self.assertIsNone(self.reader.row_factory)
        self.assertEqual(self.reader.total_changes, 0)
        self.assertNotIn("PRIVATE_TEXT", json.dumps(result))
        return result

    def test_query_only_and_caller_snapshot_are_required_and_respected(self):
        with self.assertRaises(ValueError):
            quality_report.project_quality(self.db, self.p)
        with self.assertRaises(ValueError):
            quality_report.project_quality(self.reader, "unregistered")
        self.reader.execute("BEGIN")
        self.assertEqual(self.inspect()["formal"]["active"], 0)
        self.f.publish()
        self.assertEqual(self.inspect()["formal"]["active"], 0)
        self.reader.rollback()
        self.assertEqual(self.inspect()["formal"]["active"], 1)

    def test_unsettled_decision_is_a_read_only_review_lead_until_superseded(self):
        prior = self.f.publish(title="PRIVATE_TEXT", content="Proposed split of responsibilities between teams.")
        report = self.inspect()["formal"]
        self.assertEqual(report["issue_counts"].get("pending_decision"), 1)
        self.assertEqual(report["historical_scope"], 0)
        self.assertEqual(report["examples"][0]["knowledge_id"], prior["knowledge_id"])
        self.f.publish(title="PRIVATE_TEXT", content="The division of responsibilities was approved.", replaces=prior)
        self.assertNotIn("pending_decision", self.inspect()["formal"]["issue_counts"])

    def test_active_only_current_bodies_no_old_or_other_project_equality(self):
        self.f.publish(project="other")
        prior = self.f.publish()
        keep = self.f.publish(replaces=prior, title="PRIVATE_TEXT")
        revoked = self.f.publish()
        self.f.r.revoke(self.p, revoked["knowledge_id"], revoked["revision"])
        body = self.f.body(keep)
        for identity, fields in (("copy", {}), ("different", {"limitations": "another constraint"})):
            self.db.execute("INSERT INTO knowledge VALUES(?,?,1,?,?)",
                            (self.p, identity, json.dumps({**body, **fields}), self.now))
            self.db.execute("INSERT INTO active VALUES(?,?,1)", (self.p, identity))
        result = self.inspect()["formal"]
        self.assertEqual((result["total_ids"], result["active"], result["revoked"], result["revisions"]),
                         (4, 3, 1, 5))
        self.assertEqual(result["validation_levels"], {"reported": 3})
        self.assertEqual((result["exact_groups"], result["exact_extra_items"]), (1, 1))
        self.assertEqual({row["knowledge_id"] for row in result["duplicate_examples"][0]},
                         {"copy", keep["knowledge_id"]})
        self.assertEqual(result["issue_counts"]["sources_missing"], 2)
        self.assertEqual(result["issue_counts"]["exact_duplicate"], 2)
        self.assertEqual(result["same_content_groups"], 0)
        self.assertEqual(result["cached_health"]["state"], "not_started")
        with patch.object(quality_report, "FORMAL_LIMIT", 1):
            small = self.inspect()["formal"]
            self.assertTrue(small["truncated"])
            self.assertEqual(small["checked"], 1)

    def test_shared_text_with_different_titles_is_only_a_lead(self):
        first = self.f.publish(title="PRIVATE_TEXT A", content="One useful reference " + "x" * 11)
        second = self.f.publish(title="PRIVATE_TEXT B", content="One\n   useful reference " + "x" * 11)
        self.f.publish(content="a" * 31)
        self.f.publish(content="a" * 31)
        body = self.f.body(first)
        body["applicability"] = "This experiment only"
        self.f.replace_body(first, body)
        result = self.inspect()["formal"]
        self.assertEqual(result["with_findings"], 0)
        self.assertEqual(result["historical_scope"], 1)
        self.assertEqual(result["historical_examples"][0]["knowledge_id"], first["knowledge_id"])
        self.assertEqual(result["same_content_groups"], 1)
        self.assertEqual({item["knowledge_id"] for item in result["same_content_examples"][0]},
                         {first["knowledge_id"], second["knowledge_id"]})
        self.assertEqual(result["exact_groups"], 0)

    def test_withdrawn_source_and_recovery_are_checked_even_when_cache_is_old(self):
        record, events = self.f.source(("failed", "succeeded"))
        self.f.finish()
        self.assertEqual(self.inspect()["formal"]["with_findings"], 0)
        self.db.execute("UPDATE events SET outcome='invalidated' WHERE id=?", (events[-1]["id"],))
        before = self.f.authority()
        result = self.inspect()["formal"]
        self.assertEqual(result["issue_counts"]["source_unavailable"], 1)
        self.assertEqual(result["examples"][0]["knowledge_id"], record["knowledge_id"])
        self.assertEqual(self.f.authority(), before)

    def test_work_batches_keep_per_memory_limits_and_distinct_expected_hashes(self):
        _, events = self.f.source(("succeeded",))
        key = events[0]["id"]
        self.db.execute("UPDATE events SET capture_digest='live' WHERE project=? AND id=?", (self.p, key))
        batch = quality_report._WORK_BATCH
        count = batch * 2 + 2
        self.db.executemany("INSERT INTO work_memories VALUES(?,?,NULL,1,'{}','hash','ws','c',NULL,NULL,NULL,?)",
                            ((self.p, f"w{i:03}", self.now) for i in range(count)))
        self.db.executemany("INSERT INTO work_memory_sources VALUES(?,?,?,?,'1')",
                            ((self.p, f"w{i:03}", key, "old" if i in (batch - 1, batch) else "live")
                             for i in range(count)))
        self.db.executemany("INSERT INTO work_memory_sources VALUES(?, 'w000',?,'gone','1')",
                            ((self.p, f"extra-{i:03}") for i in range(quality_report.knowledge_health.MAX_REFS + 1)))
        queries = []
        self.reader.set_trace_callback(queries.append)
        try:
            result = self.inspect()["work"]
        finally:
            self.reader.set_trace_callback(None)
        self.assertEqual(result["checked"], count)
        self.assertEqual(result["issue_counts"], {"source_changed": 2, "source_missing": 1, "source_check_partial": 1})
        self.assertEqual(sum("ref CROSS JOIN events e" in sql for sql in queries), 3)

    def test_claimed_tool_success_must_have_current_support(self):
        record, events = self.f.source(("succeeded",))
        self.f.replace_body(record, {**self.f.body(record), "validation_level": "tool_success"})
        self.assertEqual(self.inspect()["formal"]["with_findings"], 0)
        self.db.execute("UPDATE events SET outcome='call_completed' WHERE id=?", (events[0]["id"],))
        self.assertEqual(self.inspect()["formal"]["issue_counts"], {"source_tool_success_missing": 1})

    def test_pending_sources_and_work_are_separate_from_published(self):
        _, events = self.f.source(("succeeded",))
        event_id = events[0]["id"]
        self.db.execute("UPDATE events SET outcome='invalidated' WHERE id=?", (event_id,))
        self.db.execute("INSERT INTO candidates VALUES('held',?,'missing',1,'{}','deferred',?)", (self.p, self.now))
        self.db.execute("INSERT INTO candidates SELECT 'new',project,problem,problem_revision+1,body,"
                        "'candidate',created FROM candidates WHERE status='published' LIMIT 1")
        self.db.execute("INSERT INTO work_memories VALUES(?,?,NULL,1,'{}','hash','ws','c',NULL,NULL,NULL,?)",
                        (self.p, "summary", self.now))
        self.db.execute("INSERT INTO work_memory_sources VALUES(?,? ,?,'hash','1')", (self.p, "summary", event_id))
        result = self.inspect()
        candidates = result["candidates"]
        self.assertEqual(candidates["pending"], 2)
        self.assertEqual(candidates["pending_problem_missing"], 1)
        self.assertEqual(candidates["pending_problem_changed"], 1)
        self.assertEqual(candidates["evidence_issues"]["source_invalidated"], 1)
        self.assertEqual(candidates["with_findings"], 2)
        self.assertEqual({item["candidate_id"] for item in candidates["problem_examples"]}, {"new", "held"})
        self.assertEqual(result["work"]["issue_counts"]["source_unavailable"], 1)
        self.assertEqual(result["work"]["examples"][0]["memory_id"], "summary")

    def test_candidate_checks_separate_recovery_unresolved_feedback_and_conflict(self):
        _, events = self.f.source(("failed", "succeeded"))
        self.db.execute("UPDATE candidates SET status='candidate'")
        self.assertEqual(self.inspect()["candidates"]["with_findings"], 0)
        self.db.execute("UPDATE events SET outcome='failed' WHERE id=?", (events[-1]["id"],))
        self.assertEqual(self.inspect()["candidates"]["evidence_issues"], {"source_unresolved_failure": 1})
        self.db.execute("UPDATE events SET outcome='succeeded' WHERE id=?", (events[-1]["id"],))
        self.db.execute("UPDATE problem_events SET role='feedback' WHERE event=?", (events[0]["id"],))
        result = self.inspect()["candidates"]
        self.assertEqual(result["evidence_issues"], {"source_feedback_requires_review": 1})
        self.db.execute("UPDATE events SET outcome='conflict' WHERE id=?", (events[0]["id"],))
        result = self.inspect()["candidates"]
        self.assertEqual(result["evidence_issues"], {"source_operation_conflict": 1})
        with patch.object(quality_report, "CANDIDATE_LIMIT", 0):
            partial = self.inspect()["candidates"]
            self.assertTrue(partial["truncated"])
            self.assertEqual(partial["evidence_checked"], 0)

    def test_deep_work_limit_and_deadline_preserve_checked_rows(self):
        self.db.executemany("INSERT INTO work_memories VALUES(?,?,NULL,1,'{}','hash','ws','c',NULL,NULL,NULL,?)",
                            ((self.p, f"w{i:04}", self.now) for i in range(257)))
        normal = self.inspect()["work"]
        self.assertEqual((normal["checked"], normal["truncated"], normal["deadline_reached"]), (256, True, False))
        deep = quality_report.project_quality(self.reader, self.p, now=self.now, deep_work=True)["work"]
        self.assertEqual((deep["checked"], deep["truncated"], deep["with_findings"]), (257, False, 257))
        self.assertEqual(len(deep["examples"]), 5)
        detailed = quality_report.project_quality(self.reader, self.p, examples=75)["work"]
        self.assertEqual(len(detailed["examples"]), 75)
        self.assertEqual(detailed["issue_counts"], normal["issue_counts"])
        with patch("agent_learning.quality_report.time.monotonic", side_effect=[1, 2, 3]):
            timed = quality_report.project_quality(self.reader, self.p, deep_work=True, deadline=3)["work"]
        self.assertTrue(timed["deadline_reached"])
        self.assertTrue(timed["truncated"])
        self.assertEqual(timed["checked"], 2)
        self.assertEqual(timed["issue_counts"], {"source_links_missing": 2})
        self.assertEqual(self.reader.total_changes, 0)

    def observation(self, number, scope, *, project=None, delivery="persistent", age=0, raw=None):
        if raw is None:
            raw = json.dumps([{"kind": "file_update", "item_id": "m", "digest": "same", "chars": 110,
                               "revision": 1}])
        self.db.execute("INSERT INTO context_output_observations VALUES(?,?, 'c','','host',1,?,'task',1,'',"
                        "1,?,130,'raw',?,?)", (str(number), project or self.p, scope, delivery, raw, self.now - age))

    def test_only_exact_repeats_in_persistent_scope_and_recent_retained_rows(self):
        self.observation(1, "a")
        self.observation(2, "a")
        self.observation(3, "b")
        self.observation(4, "a", delivery="ephemeral")
        self.observation(5, "a", project="other")
        self.observation(6, "a", age=31 * 86400)
        self.observation(7, "a", raw="[]")
        self.observation(8, "a", raw="PRIVATE_TEXT")
        self.observation(9, "a", raw="[null]")
        result = self.inspect()["context"]
        self.assertEqual(result["outputs"], 7)
        self.assertEqual(result["malformed"], 2)
        self.assertEqual(result["metadata_only"], 1)
        self.assertEqual(result["cards_by_kind"], {"file_update": 4})
        self.assertEqual(result["persistent_exact_repeats"], 1)
        self.assertEqual(result["repeat_chars"], 110)
        self.assertEqual(result["repeats_by_kind"], {"file_update": 1})
        self.assertEqual(result["repeat_chars_by_kind"], {"file_update": 110})
        self.assertEqual(result["file_update_repeats_by_state"], {"unknown": 1})
        self.assertEqual(result["file_updates_by_evidence"], {"unknown": 4})
        self.assertEqual(result["file_update_repeat_chars_by_state"], {"unknown": 110})
        with patch.object(quality_report, "OUTPUT_LIMIT", 3):
            result = self.inspect()["context"]
            self.assertEqual(result["outputs"], 3)
            self.assertTrue(result["truncated"])

    def test_file_evidence_aggregates_only_allowlisted_observations(self):
        for number, tags in enumerate(({"file_warning": "identity_missing"}, {"file_warning": "unverified"},
                {"file_state_digest": "a" * 64}, {"file_warning": "PRIVATE_TEXT"}, {"file_warning": []}, {})):
            card = dict(kind="file_update", item_id="m", digest="same", chars=20, revision=1, **tags)
            self.observation(number, "a", raw=json.dumps([card]))
        result = self.inspect()["context"]
        self.assertEqual(result["file_updates_by_evidence"],
            {"identity_missing": 1, "unverified": 1, "verified_metadata": 1, "unknown": 3})
        self.assertEqual(result["file_update_repeats_by_state"], {"unknown": 5})
        self.assertNotIn("PRIVATE_TEXT", json.dumps(result))

    def test_mixed_legacy_warnings_compare_only_the_visible_file_metadata(self):
        for number, stamp in enumerate((None, "a" * 64, "a" * 64, "b" * 64)):
            card = dict(kind="file_update", item_id="m", digest="same", chars=20, revision=1,
                        file_warning="identity_missing", file_state_digest=stamp)
            self.observation(number, "a", raw=json.dumps([card]))
        result = self.inspect()["context"]
        self.assertEqual(result["file_updates_by_evidence"],
                         {"identity_missing": 1, "identity_missing_with_metadata": 3})
        self.assertEqual(result["file_update_repeats_by_state"], {"unknown": 1, "same": 1, "changed": 1})

    def test_identical_text_compares_only_adjacent_file_metadata_in_the_same_scope_and_revision(self):
        def add(n, state, *, text="same", revision=1, **options):
            card = {"kind": "file_update", "item_id": "m", "revision": revision, "chars": 110, "digest": text}
            if state is not None:
                card["file_state_digest"] = state
            self.observation(n, options.pop("scope", "a"), raw=json.dumps([card]), **options)
        first, second = "a" * 64, "b" * 64
        add(1, first)
        add(2, second, scope="b")
        add(3, second, delivery="ephemeral")
        add(4, first)
        add(5, second)
        add(6, first)
        add(7, None)
        add(8, first)
        add(9, "PRIVATE_TEXT")
        add(10, "PRIVATE_TEXT")
        add(11, second, text="different")
        add(12, second)
        add(13, second, revision=2)
        result = self.inspect()["context"]
        self.assertEqual(result["persistent_exact_repeats"], 7)
        self.assertEqual(result["repeats_by_kind"], {"file_update": 7})
        self.assertEqual(result["file_update_repeats_by_state"], {"same": 1, "changed": 2, "unknown": 4})
        self.assertEqual(result["file_update_repeat_chars_by_state"], {"same": 110, "changed": 220, "unknown": 440})
        self.assertEqual(result["repeat_examples"], [
            {"kind": "file_update", "item_id": "m", "repeats": 7,
             "file_state_counts": result["file_update_repeats_by_state"]}])
        self.assertNotIn(first, json.dumps(result))

    def test_no_adoptions_is_not_evidence_of_bad_knowledge(self):
        record = self.f.publish()
        for i, project, age in ((1, self.p, 1), (2, "other", 1), (3, self.p, 31 * 86400)):
            self.db.execute("INSERT INTO learning_exposures VALUES(?,?,'c','','t',1,1,1,'',1,?,1,'hook',?)",
                            (str(i), project, record["knowledge_id"], self.now - age))
        result = self.inspect()
        self.assertEqual(result["usage"], {"task_exposures": {"hook": 1}, "reported_adoptions": 0})
        self.assertEqual(result["formal"]["with_findings"], 0)
