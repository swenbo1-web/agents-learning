"""Evidence-first review suggestions use only current knowledge revisions."""
import json
import sqlite3
import time
import unittest
from unittest.mock import patch

from agent_learning import quality_priority, quality_report
from tests import test_knowledge_health as fixtures


class ReviewPriorityTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.KnowledgeHealthTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.db, self.p = self.f.r.db, self.f.p
        self.db.execute("INSERT INTO projects(id) VALUES('other')")
        self.reader = sqlite3.connect((self.f.home / "runtime.sqlite3").as_uri() + "?mode=ro", uri=True)
        self.addCleanup(self.reader.close)
        self.reader.execute("PRAGMA query_only=ON")
        self.now = time.time() + 60

    def expose(self, record, identity, task, *, method="hook", chat="PRIVATE_chat", epoch=1, project=None,
               agent="", version=1, age=1):
        self.db.execute("INSERT INTO learning_exposures VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (identity, project or self.p, chat, agent, task, version, version, version,
                         "assigned" if agent else "", epoch, record["knowledge_id"], record["revision"],
                         method, self.now - age))

    def adopt(self, exposure, identity):
        self.db.execute("INSERT INTO knowledge_adoptions SELECT ?,project,conversation,agent,task_id,task_revision,"
                        "task_write_version,execution_epoch,assignment_id,host_epoch,knowledge_id,knowledge_revision,"
                        "NULL,id,?,'digest',? FROM learning_exposures WHERE id=?",
                        (identity, identity, self.now, exposure))

    def priority(self, examples=50):
        report = quality_report.project_quality(self.reader, self.p, now=self.now, examples=examples)
        self.assertEqual(self.reader.total_changes, 0)
        self.assertFalse(self.reader.in_transaction)
        self.assertNotIn("PRIVATE_", json.dumps(report))
        return report["review_priority"]

    def test_method_assignment_and_revision_replays_are_one_task(self):
        record = self.f.publish(title="PRIVATE_review_subject")
        self.expose(record, "e1", "PRIVATE_same")
        self.expose(record, "e2", "PRIVATE_same", method="mcp")
        self.expose(record, "e3", "PRIVATE_same", agent="child", version=2)
        self.expose(record, "e4", "old", age=31 * 86400)
        self.expose(record, "e5", "future", age=-1)
        self.expose(record, "e6", "other-project", project="other")
        self.assertEqual(self.priority()["recommended"], 0)
        self.expose(record, "e7", "PRIVATE_same", chat="dsh:default:PRIVATE_chat")
        self.expose(record, "e8", "PRIVATE_same", epoch=2)
        result = self.priority()
        self.assertEqual(result["exposures"]["checked"], 5)
        item, = result["examples"]
        self.assertEqual(item["reason"], "reference_in_use")
        self.assertEqual((item["distinct_tasks"], item["exposed_tasks"], item["reported_adoption_tasks"]), (3, 3, 0))

    def test_adoption_has_to_match_the_original_exposure(self):
        record = self.f.publish()
        self.expose(record, "old", "t", age=31 * 86400)
        self.adopt("old", "a")
        self.adopt("old", "b")
        item, = self.priority()["examples"]
        self.assertEqual((item["distinct_tasks"], item["exposed_tasks"], item["reported_adoption_tasks"]), (1, 0, 1))
        self.db.execute("UPDATE knowledge_adoptions SET host_epoch=host_epoch+1 WHERE id='a'")
        self.db.execute("UPDATE knowledge_adoptions SET assignment_id='different' WHERE id='b'")
        result = self.priority()
        self.assertEqual(result["reported_adoptions"]["unmatched"], 2)
        self.assertEqual(result["recommended"], 0)

    def test_risk_before_use_and_reports_before_displays(self):
        risk, events = self.f.source(("succeeded",))
        self.db.execute("UPDATE events SET outcome='invalidated' WHERE id=?", (events[0]["id"],))
        changed = self.f.publish()
        self.db.execute("UPDATE problems SET revision=revision+1 WHERE id IN (SELECT problem_id "
                        "FROM knowledge_sources WHERE knowledge_id=?)", (changed["knowledge_id"],))
        frequent = self.f.publish()
        for i in range(4):
            self.expose(frequent, str(i), str(i))
        used = self.f.publish()
        self.expose(used, "claim", "single")
        self.adopt("claim", "report")
        historical = self.f.publish()
        self.f.replace_body(historical, {**self.f.body(historical), "applicability": "This experiment only"})
        self.expose(historical, "history", "once")
        before = self.f.authority()
        result = self.priority()
        self.assertEqual(self.f.authority(), before)
        self.assertEqual([i["knowledge_id"] for i in result["examples"]],
                         [r["knowledge_id"] for r in (risk, changed, used, frequent, historical)])
        self.assertEqual(result["by_reason"], {"source_risk": 1, "source_changed": 1, "reference_in_use": 2,
                                               "historical_scope": 1})
        small = self.priority(examples=0)
        self.assertEqual(small["by_reason"], result["by_reason"])
        self.assertFalse(small["truncated"])
        self.assertTrue(small["examples_truncated"])
        self.assertEqual(small["examples"], [])

    def test_unresolved_counterexample_is_not_an_adoption_and_survives_window(self):
        record = self.f.publish()
        self.f.r.feedback(self.p, "feedback", "PRIVATE_issue", knowledge_id=record["knowledge_id"])
        self.db.execute("UPDATE knowledge_feedback SET created=?", (self.now - 90 * 86400,))
        item, = self.priority()["examples"]
        self.assertEqual((item["reason"], item["distinct_tasks"]), ("source_risk", 0))
        self.assertTrue(item["unresolved_counterexample"])
        self.db.execute("UPDATE knowledge_feedback SET disposition='dismissed'")
        self.assertEqual(self.priority()["recommended"], 0)

    def test_tool_success_stays_distinct_from_unverified_and_needs_current_support(self):
        record, events = self.f.source(("succeeded",))
        self.f.replace_body(record, {**self.f.body(record), "validation_level": "tool_success"})
        self.expose(record, "a", "a")
        self.expose(record, "b", "b")
        reference = self.f.publish()
        self.expose(reference, "c", "c")
        self.expose(reference, "d", "d")
        self.assertEqual([item["reason"] for item in self.priority()["examples"]],
                         ["reference_in_use", "repeated_tool_success"])
        self.db.execute("UPDATE events SET outcome='call_completed' WHERE id=?", (events[0]["id"],))
        self.assertEqual(self.priority()["examples"][0]["reason"], "source_risk")

    def test_replaced_and_revoked_items_do_not_transfer_popularity(self):
        old = self.f.publish()
        self.expose(old, "a", "a")
        self.expose(old, "b", "b")
        self.adopt("a", "adopt")
        current = self.f.publish(replaces=old)
        self.assertEqual(self.priority()["recommended"], 0)
        self.expose(current, "c", "c")
        self.expose(current, "d", "d")
        self.assertEqual(self.priority()["examples"][0]["distinct_tasks"], 2)
        self.f.r.revoke(self.p, current["knowledge_id"], current["revision"])
        self.assertEqual(self.priority()["checked"], 0)

    def test_receipt_and_formal_limits_propagate_to_priority(self):
        record = self.f.publish()
        for i in range(3):
            self.expose(record, str(i), str(i), age=i)
            self.adopt(str(i), "adopt" + str(i))
        with patch.object(quality_priority, "RECEIPT_LIMIT", 2):
            result = self.priority()
            self.assertTrue(result["truncated"])
            for source in ("exposures", "reported_adoptions"):
                self.assertTrue(result[source]["truncated"])
                self.assertEqual(result[source]["checked"], 2)
        self.f.publish()
        with patch.object(quality_report, "FORMAL_LIMIT", 1):
            partial = self.priority()
            self.assertTrue(partial["truncated"])
            self.assertEqual(partial["checked"], 1)
