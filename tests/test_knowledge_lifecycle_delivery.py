"""The same evidence cannot become fresh advice by switching memory channels."""
import json
import unittest
from unittest.mock import patch

from agent_learning import candidate_references as candidates
from agent_learning.candidate_reference_context import card
from agent_learning.knowledge_index import _RECHECK_LOOKAHEAD
from agent_learning.knowledge_output import read_page, search_preview
from agent_learning.mcp import Server
from tests import test_context_dedup as fixtures


class LifecycleDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.ContextDedupTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.r, self.p = self.f.r, self.f.p

    def publish(self, title, content, *, historical=False, capture=False):
        source = self.f.source(content, capture=capture)
        return self.f.published(source, title=title, content=content,
            applicability="This experiment only" if historical else "All environments")

    def test_current_beats_stronger_historical_match_before_limit_and_on_cache_hit(self):
        old, _ = self.publish("dedupfocus dedupfocus", "dedupfocus old advice", historical=True)
        current, _ = self.publish("Current procedure", "dedupfocus new advice")
        for automatic in (True, False):
            for _ in range(2):
                items = self.r.search(self.p, "dedupfocus", limit=1, _automatic=automatic)["items"]
                self.assertEqual([x["knowledge_id"] for x in items], [current["knowledge_id"]])
        all_hits = self.r.search(self.p, "dedupfocus")["items"]
        self.assertEqual([x["knowledge_id"] for x in all_hits], [current["knowledge_id"], old["knowledge_id"]])
        self.assertNotIn("old advice", json.dumps(search_preview({"items": all_hits})))
        self.assertIn("old advice", read_page(self.r.read(self.p, old["knowledge_id"]))["content"])
        for compact in (False, True):
            cards = self.f.formal_cards(self.f.context(compact=compact))
            self.assertEqual(cards[0]["knowledge_id"], current["knowledge_id"])
            self.assertIn("new advice", cards[0]["content_summary"])

    def test_pending_decision_is_neutral_even_on_old_revisions_and_work_history(self):
        published, source = self.f.published(title="dedupfocus 甲组负责存储", content="dedupfocus 甲组负责存储。",
            limitations="验收通过。管理员确认仍待核实。")
        key = published["knowledge_id"]
        for _ in range(2):
            hit = search_preview(self.r.search(self.p, "dedupfocus"))["items"][0]
            self.assertEqual(hit["reference_status"], "pending_decision")
            self.assertTrue(hit["read_required"])
            self.assertNotIn("甲组", json.dumps(hit, ensure_ascii=False))
        self.assertIn("甲组", read_page(self.r.read(self.p, key))["content"])
        output = self.f.context()
        self.assertIn("pending_decision", output)
        self.assertNotIn("甲组", output)
        self.assertNotIn(source["memory"]["memory_id"], output)
        current, _ = self.publish("Current mapping", "dedupfocus current procedure")
        self.assertEqual(self.r.search(self.p, "dedupfocus", limit=1, _automatic=True)["items"][0]["knowledge_id"],
                         current["knowledge_id"])

    def test_pending_candidate_checks_full_text_before_card_and_preserves_manual_read(self):
        self.f.enable_candidates()
        draft, _ = self.f.candidate(title="dedupfocus ownership: Team Orange", content="dedupfocus draft",
            limitations="Source. " + "x" * 200 + " Pending owner approval.")
        hit, = candidates.search(self.r, self.p, "dedupfocus", context_handle=self.f.handle,
                                 workspace=self.f.workspace, delivery="persistent", limit=1)
        self.assertEqual(hit["candidate_id"], draft["candidate_id"])
        self.assertIn("pending_decision", card(hit))
        self.assertNotIn("Orange", card(hit))
        manual = candidates.read(self.r, self.p, self.f.handle, hit["candidate_id"], hit["reference_version"])
        self.assertEqual(manual["reference_status"], "pending_decision")
        self.assertEqual(manual["content"], "dedupfocus draft")

    def test_only_historical_hits_are_bounded_and_keep_a_neutral_reference(self):
        for i in range(15):
            self.publish("dedupfocus dump " + str(i), "dedupfocus old claim " + str(i), historical=True)
        with patch.object(self.r, "_public", wraps=self.r._public) as load:
            result = self.r.search(self.p, "dedupfocus", limit=1, _automatic=True)
        self.assertLessEqual(load.call_count, 1 + _RECHECK_LOOKAHEAD)
        self.assertEqual(len(result["items"]), 1)
        preview = search_preview(result)["items"][0]
        self.assertEqual(preview["reference_status"], "historical_scope")
        self.assertFalse(preview["content_summary"])
        self.assertEqual(len(self.f.formal_cards(self.f.context())), 1)
        self.assertEqual(self.f.formal_cards(self.f.context()), [])
        self.assertEqual(len(self.f.formal_cards(self.f.context(compact=True))), 1)
        self.assertEqual(len(self.r.search(self.p, "dedupfocus")["items"]), 5)
        fresh, _ = self.publish("current", "dedupfocus current claim")
        self.assertEqual(self.r.search(self.p, "dedupfocus", limit=1, _automatic=True)["items"][0]["knowledge_id"],
                         fresh["knowledge_id"])

    def test_event_outcome_blocks_formal_and_work_replay_without_operation_row(self):
        content = "dedupfocus forbidden instruction"
        record, source = self.publish("dedupfocus hidden assertion", content, capture=True)
        for outcome, status in (("conflict", "conflicted"), ("denied", "denied")):
            with self.subTest(outcome=outcome):
                self.r.db.execute("UPDATE events SET outcome=? WHERE id=?", (outcome, source["event"]["id"]))
                self.assertEqual(self.r.read(self.p, record["knowledge_id"])["source_health"], status)
                self.assertFalse(self.r.search(self.p, "dedupfocus", _automatic=True)["items"])
                for delivery in ("ephemeral", "persistent"):
                    text = self.f.context(delivery=delivery, compact=True)
                    self.assertNotIn("forbidden instruction", text)
                    self.assertNotIn("hidden assertion", text)
                manual = self.r.work_search(self.p, "dedupfocus")["items"][0]
                self.assertEqual(manual["state"], status)
                self.assertEqual(manual["reference_status"], "source_recheck")
                self.assertFalse(manual["summary"])
                self.assertFalse(manual["automatic_eligible"])
                self.assertNotIn("forbidden instruction", manual["title"])
                page = self.r.work_read(self.p, source["memory"]["memory_id"])
                self.assertEqual(page["content"], content)
                self.assertEqual(page["reference_status"], "source_recheck")

    def test_historical_publication_cannot_reappear_via_its_own_work_source(self):
        old = "dedupfocus previously proposed a private draft."
        publication, source = self.publish("dedupfocus draft", old, historical=True, capture=True)
        memory = source["memory"]["memory_id"]
        for delivery in ("persistent", "ephemeral"):
            text = self.f.context(delivery=delivery, compact=True)
            self.assertIn(publication["knowledge_id"], text)
            self.assertNotIn(memory, text)
            self.assertNotIn("private draft", text)
        server = Server(self.r, self.p, context_handle=self.f.handle, workspace=self.f.workspace)
        args = {"memory_id": memory, "expected_revision": 1}
        first = server.call("work_memory_read", args)
        self.assertEqual(first["content"], old)
        self.assertEqual(first["published_knowledge_risk"][0]["reason"], "historical_scope")
        again = server.call("work_memory_read", args)
        self.assertTrue(again["already_read"])
        self.assertEqual(again["reference_status"], "source_recheck")
        self.assertFalse(again["automatic_eligible"])

    def test_changed_case_removes_stale_work_statement_but_retains_independent_observation(self):
        record, source = self.publish("dedupfocus evidence", "dedupfocus previous rule.", capture=True)
        other = self.f.source("dedupfocus independent observation.")
        item = self.r.read(self.p, record["knowledge_id"])
        self.r.db.execute("UPDATE problems SET revision=revision+1 WHERE id=?", (item["sources"][0]["problem_id"],))
        self.assertTrue(self.r.read(self.p, record["knowledge_id"])["problem_changed"])
        output = self.f.context()
        self.assertNotIn("previous rule", output)
        self.assertNotIn(source["memory"]["memory_id"], output)
        self.assertIn(other["memory"]["memory_id"], output)

    def test_historical_candidate_checks_full_scope_and_yields_to_current_candidate(self):
        self.f.enable_candidates()
        historic, _ = self.f.candidate(title="dedupfocus forbidden draft", content="dedupfocus old advice",
            applicability="For this fixture. " + "x" * 135 + " This experiment only")
        def matches():
            return candidates.search(self.r, self.p, "dedupfocus", context_handle=self.f.handle,
                                     workspace=self.f.workspace, delivery="persistent", limit=1)
        hit = matches()[0]
        self.assertEqual(hit["candidate_id"], historic["candidate_id"])
        refreshed = candidates.revalidate(self.r, self.p, hit, context_handle=self.f.handle,
            workspace=self.f.workspace, query="dedupfocus")
        self.assertIn("historical_scope", card(refreshed))
        self.assertNotIn("forbidden draft", card(refreshed))
        manual = candidates.read(self.r, self.p, self.f.handle, hit["candidate_id"], hit["reference_version"])
        self.assertEqual(manual["reference_status"], "historical_scope")
        self.assertEqual(manual["content"], "dedupfocus old advice")
        current, _ = self.f.candidate(title="current record", content="dedupfocus new advice")
        self.assertEqual(matches()[0]["candidate_id"], current["candidate_id"])

    def test_missing_links_do_not_supply_work_advice(self):
        source = self.f.source("dedupfocus never promote orphaned text")
        memory = source["memory"]["memory_id"]
        self.r.db.execute("DELETE FROM work_memory_sources WHERE project=? AND memory_id=?", (self.p, memory))
        self.assertNotIn("orphaned text", self.f.context())
        page = self.r.work_read(self.p, memory)
        self.assertEqual(page["state"], "missing")
        self.assertFalse(page["automatic_eligible"])
