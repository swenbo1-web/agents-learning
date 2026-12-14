"""Actual assembled cards, bounded metadata, and optional diagnostic failures."""
from __future__ import annotations

import json
import os
import time
import unittest
from unittest.mock import patch

from agent_learning.context_observations import describe
from agent_learning.context_dedup import ContextDedup
from agent_learning.quality_report import _context
from agent_learning.runtime import Runtime, encode, digest
from tests import test_context_dedup as fixtures


class ContextObservationTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.ContextDedupTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.r, self.p = self.f.r, self.f.p

    def rows(self):
        return list(self.r.db.execute("SELECT * FROM context_output_observations "
            "WHERE project=? ORDER BY rowid", (self.p,)))

    def owner(self, *, runtime=None, conversation="reader", agent=None, epoch=1, delivery="persistent"):
        r = runtime or self.r
        return ContextDedup(r, self.p, conversation, agent, self.f.workspace,
                            r.task(self.p, self.f.conversation), epoch, delivery, {})

    def test_unknown_work_output_is_observed_without_becoming_dedup_coverage(self):
        source = self.f.source(file=True, observed=True)
        self.r.db.execute("UPDATE events SET outcome='unknown' WHERE id=?", (source["event"]["id"],))
        text = self.f.context(tool_only=True, raw={"tool_name": "read", "tool_input": {"path": "ledger.py"}})
        self.assertTrue(self.f.work_cards(text))
        row = self.rows()[-1]
        cards = json.loads(row["cards"])
        self.assertEqual(len(cards), len(self.f.work_cards(text)))
        self.assertEqual(row["output_chars"], len(text))
        self.assertEqual(row["output_digest"], digest(text))
        self.assertEqual(cards[0]["state"], "unknown")
        self.assertEqual(cards[0]["validation_level"], "tool_observed")

    def test_formal_candidate_and_work_are_separate_complete_card_kinds(self):
        lines = [encode({"knowledge_id": "formal", "revision": 1, "content_summary": "private-content"}),
                 '[待定参考 / unpublished; 非验证结论] ' + encode({"candidate_id": "candidate", "reference_version": "v1"}),
                 '[工作历史] ' + encode({"memory_id": "work", "revision": 2, "state": "unknown",
                     "reference_role": "source_update", "file_state_changed": True,
                     "related_memories": [{"memory_id": "other", "revision": 1}]})]
        output = "\n".join(lines)
        data = describe(output)
        self.assertEqual([card["kind"] for card in data["cards"]], ["formal", "candidate", "file_update"])
        self.assertEqual(data["cards"][-1]["member_count"], 2)
        self.assertEqual([card["chars"] for card in data["cards"]], list(map(len, lines)))
        self.assertNotIn("private-content", encode(data))
        self.assertNotIn("content_summary", encode(data))

    def test_source_risk_does_not_disappear_from_observations(self):
        for update in ({"source_changed": True}, {"published_knowledge_risk": ["revoked"]}):
            text = '[工作历史] ' + encode(dict(memory_id="risk", reference_role="source_update", **update))
            self.assertEqual(describe(text)["cards"][0]["kind"], "source_update")

    def test_identical_file_notices_can_describe_distinct_metadata_and_a_return_to_the_first_state(self):
        self.f.source(file=True)
        self.f.context()
        path = self.f.workspace / "ledger.py"
        start = time.time() + 1
        observed = []
        for n, content in enumerate(("first edit", "second longer edit", "first edit")):
            path.write_text(content, encoding="utf-8")
            if n == 0:
                first = path.stat()
            if n == 2:
                os.utime(path, ns=(first.st_atime_ns, first.st_mtime_ns))
            with patch("agent_learning.work_notice_delivery.time.time", return_value=start + n * 31):
                output = self.f.context()
            entry = json.loads(self.rows()[-1]["cards"])[0]
            self.assertEqual(entry["kind"], "file_update")
            self.assertNotIn("file_state_digest", output)
            self.assertNotIn("ledger.py", encode(entry))
            self.assertNotIn("mtime_ns", encode(entry))
            observed.append(entry)
        self.assertEqual(len({card["digest"] for card in observed}), 1)
        self.assertNotEqual(observed[0]["file_state_digest"], observed[1]["file_state_digest"])
        self.assertEqual(observed[0]["file_state_digest"], observed[2]["file_state_digest"])
        report = _context(self.r.db, self.p, start, start + 62, 1)
        self.assertEqual(report["repeats_by_kind"], {"file_update": 2})
        self.assertEqual(report["file_update_repeats_by_state"], {"changed": 2})

    def test_only_complete_visible_paths_and_members_determine_the_observed_state(self):
        path, hidden = "visible.py", "private-companion.py"
        checkout = "c" * 64
        primary = {"memory_id": "a", "revision": 1}
        related = {"memory_id": "b", "revision": 2}
        card = dict(primary, reference_role="source_update", file_state_changed=True,
                    related_memories=[related], files=[{"path": path}])

        def member(identity, *, root=checkout, size=1, other=2):
            files, states = [], {}
            for name, length in ((path, size), (hidden, other)):
                version = {"status": "stat_observed", "size": length, "mtime_ns": 77777777}
                files.append({"relative_path": name, "checkout_key": root, "current_version": version})
                states[name] = digest(version)
            return dict(identity, files=files, file_state=states)

        def observe(second, *, first=None, rendered=card):
            item = {"_notice_members": [first or member(primary), second],
                    "_visible_file_paths": {path}, "file_state_changed": True}
            prefix = '[工作历史] ' + encode({"memory_id": "before", "revision": 3, "summary": "line\u2028break"})
            text = prefix + "\n[工作历史] " + encode(rendered)
            with patch("pathlib.Path.stat", side_effect=AssertionError("must not recheck a file")):
                result = describe(text, work_delivered=[{}, item])["cards"][-1]
            for raw in (path, hidden, checkout, "77777777"):
                self.assertNotIn(raw, encode(result))
            return result.get("file_state_digest")

        state = observe(member(related))
        self.assertRegex(state, "^[0-9a-f]{64}$")
        self.assertEqual(state, observe(member(related, other=30), first=member(primary, other=40)))
        self.assertNotEqual(state, observe(member(related, root="d" * 64), first=member(primary, root="d" * 64)))
        self.assertIsNone(observe(member(related, size=2)))
        self.assertIsNone(observe(member(primary)))
        self.assertIsNone(observe(member(related), rendered=dict(card, files=[])))
        self.assertIsNone(observe(member(related), rendered=dict(card, files=[{"path": "visible…"}])))
        self.assertIsNone(observe(member(related), rendered=dict(card, source_files_unverified=True)))

    def test_missing_file_metadata_does_not_affect_the_notice_or_exposure(self):
        self.f.source(file=True)
        self.f.context()
        before = self.r.db.execute("SELECT file_state FROM work_exposures").fetchone()[0]
        (self.f.workspace / "ledger.py").write_text("changed verified file", encoding="utf-8")
        with patch("agent_learning.context_observations._file_state_digest", side_effect=KeyError("missing")):
            text = self.f.context()
        self.assertTrue(self.f.work_cards(text)[0]["file_state_changed"])
        observed = json.loads(self.rows()[-1]["cards"])[0]
        self.assertEqual(observed["kind"], "file_update")
        self.assertNotIn("file_state_digest", observed)
        self.assertNotEqual(before, self.r.db.execute("SELECT file_state FROM work_exposures").fetchone()[0])
        self.assertFalse(self.f.work_cards(self.f.context()))

    def test_repeated_outputs_are_distinct_observations_not_a_latest_state(self):
        owner = self.owner()
        text = '[工作历史] ' + encode({"memory_id": "one", "revision": 1, "read_required": True})
        owner.flush(output=text)
        owner.flush(output=text)
        rows = self.rows()
        self.assertEqual(len(rows), 2)
        self.assertNotEqual(rows[0]["id"], rows[1]["id"])
        self.assertEqual(rows[0]["output_digest"], rows[1]["output_digest"])
        self.assertEqual(self.r.db.execute("SELECT COUNT(*) FROM work_exposures").fetchone()[0], 0)

    def test_empty_output_is_not_an_injection_and_metadata_only_is_explicit(self):
        owner = self.owner()
        owner.flush(output="")
        self.assertEqual(self.rows(), [])
        owner.flush(output="[Agent Learning] task=synthetic revision=1")
        self.assertEqual(json.loads(self.rows()[0]["cards"]), [])

    def test_optional_work_rollback_leaves_no_phantom_card(self):
        self.f.source(file=True)
        with patch.object(self.r, "work_record_exposure", side_effect=ValueError("synthetic failure")):
            text = self.f.context()
        self.assertEqual(self.f.work_cards(text), [])
        self.assertEqual(json.loads(self.rows()[-1]["cards"]), [])

    def test_tiny_budget_records_only_what_fits(self):
        self.f.source(file=True)
        self.r.config["injection_max_chars"] = 128
        text = self.f.context()
        row = self.rows()[-1]
        self.assertLessEqual(row["output_chars"], 128)
        self.assertEqual(row["output_chars"], len(text))
        self.assertEqual(json.loads(row["cards"]), [])

    def test_missing_observation_table_does_not_rollback_cards_or_cache(self):
        formal, _ = self.f.published()
        self.r.config["work_memory"]["automatic_context"] = False
        self.r.db.execute("DROP TABLE context_output_observations")
        self.assertIn(formal["knowledge_id"], self.f.context())
        self.assertEqual(self.r.db.execute("SELECT COUNT(*) FROM context_delivery_cache").fetchone()[0], 1)
        self.assertEqual(self.r.db.execute("SELECT COUNT(*) FROM context_exposures").fetchone()[0], 1)

    def test_missing_cache_table_still_allows_observation(self):
        formal, _ = self.f.published()
        self.r.config["work_memory"]["automatic_context"] = False
        self.r.db.execute("DROP TABLE context_delivery_cache")
        text = self.f.context()
        self.assertIn(formal["knowledge_id"], text)
        self.assertEqual(json.loads(self.rows()[-1]["cards"])[0]["item_id"], formal["knowledge_id"])

    def test_observation_transaction_rollback_cannot_undo_authoritative_delivery(self):
        formal, _ = self.f.published()
        self.r.db.execute("CREATE TRIGGER synthetic_observation_failure BEFORE INSERT ON context_output_observations "
                          "BEGIN SELECT RAISE(ROLLBACK,'synthetic'); END")
        self.assertIn(formal["knowledge_id"], self.f.context())
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.r.db.execute("SELECT COUNT(*) FROM context_exposures").fetchone()[0], 1)

    def test_observation_abort_preserves_optional_cache_and_timeout(self):
        formal, _ = self.f.published()
        self.r.config["work_memory"]["automatic_context"] = False
        timeout = self.r.db.execute("PRAGMA busy_timeout").fetchone()[0]
        self.r.db.execute("CREATE TRIGGER synthetic_observation_abort BEFORE INSERT ON context_output_observations "
                          "BEGIN SELECT RAISE(ABORT,'synthetic'); END")
        self.assertIn(formal["knowledge_id"], self.f.context())
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.r.db.execute("SELECT COUNT(*) FROM context_delivery_cache").fetchone()[0], 1)
        self.assertEqual(self.r.db.execute("PRAGMA busy_timeout").fetchone()[0], timeout)

    def test_parser_failure_does_not_block_context_or_cache(self):
        formal, _ = self.f.published()
        with patch("agent_learning.context_observations.describe", side_effect=ValueError("synthetic")):
            self.assertIn(formal["knowledge_id"], self.f.context())
        self.assertEqual(self.rows(), [])
        self.assertTrue(self.r.db.execute("SELECT COUNT(*) FROM context_delivery_cache").fetchone()[0])

    def test_bounded_per_owner_without_deleting_other_agent(self):
        other = self.owner(agent="child")
        other.flush(output="child-metadata")
        owner = self.owner()
        for i in range(260):
            owner.flush(output="metadata-%d" % i)
        rows = self.rows()
        self.assertEqual(sum(row["agent"] == "" for row in rows), 256)
        self.assertEqual(sum(row["agent"] == "child" for row in rows), 1)

    def test_three_metadata_windows_keep_newest_ties_and_ignore_busy_neighbours(self):
        from agent_learning.work_notice_delivery import FileNoticeGate

        owner = self.owner()
        gate = FileNoticeGate(self.r, self.p, "reader", "", "window", "persistent")
        db = self.r.db
        with self.r.transaction():
            for chat, agent in (("reader", ""), ("reader", "child"), ("other", "")):
                scope = chat + agent
                rows = [(self.p, chat, agent, scope, str(i), 10.0) for i in range(256)]
                db.executemany("INSERT INTO work_notice_delivery VALUES(?,?,?,?,?,?)", rows)
                db.executemany("INSERT INTO context_delivery_cache VALUES(?,?,?,?,1,'work',?,1,'v','m','t',?)", rows)
                db.executemany("INSERT INTO context_output_observations VALUES(?,?,?,?,'codex',1,?,"
                               "'task',1,'',1,'persistent',5,'digest','[]',?)",
                               ((scope + '-' + key, p, c, a, s, t) for p, c, a, s, key, t in rows))
            db.executemany("INSERT INTO context_delivery_cache VALUES(?,?,?,?,1,'work','x',1,'v','m','t',10)",
                           ((self.p, f"c{i}", "", f"s{i}") for i in range(15000)))
        with patch("time.time", return_value=10.0):
            owner.pending = [dict(channel="work", item_id="new", revision="1", source_version="s",
                                  material_key="m", text_key="t")]
            steps = []
            db.set_progress_handler(lambda: steps.append(None) or 0, 1000)
            try:
                owner.flush(output="metadata")
                gate._record_keys(["new"], "window")
            finally:
                db.set_progress_handler(None, 0)
        for table, key in (("context_delivery_cache", "item_id"), ("work_notice_delivery", "path_key"),
                           ("context_output_observations", "id")):
            with self.subTest(table=table):
                data = list(db.execute(f"SELECT {key} FROM {table} WHERE project=? AND conversation='reader' "
                                       "AND agent='' ORDER BY rowid", (self.p,)))
                self.assertEqual(len(data), 256)
                self.assertEqual(data[0][0], "reader-1" if key == "id" else "1")
                self.assertEqual(db.execute(f"SELECT COUNT(*) FROM {table} WHERE project=? AND "
                                            "(conversation='other' OR agent='child')", (self.p,)).fetchone()[0], 512)
        self.assertLess(len(steps), 50)

    def test_prior_receipt_adds_owner_index_once_without_losing_existing_output(self):
        from agent_learning.runtime_storage import _signature, storage_ready

        self.owner().flush(output="metadata")
        db = self.r.db
        before = [tuple(row) for row in self.rows()]
        db.execute("DROP INDEX IF EXISTS context_delivery_owner")
        legacy = "CREATE INDEX IF NOT EXISTS context_delivery_material ON context_delivery_cache(project,scope,material_key)"
        db.execute(legacy)
        db.execute("DELETE FROM runtime_storage_ready_signatures")
        old = _signature().rsplit(":startup", 1)[0] + ":startup20"
        db.execute("UPDATE runtime_storage_receipt SET signature=?,schema_cookie=? WHERE id=1",
                   (old, db.execute("PRAGMA schema_version").fetchone()[0]))
        self.assertFalse(storage_ready(self.r))
        with patch("agent_learning.runtime_storage._signature", return_value=old):
            self.assertTrue(storage_ready(self.r))
        upgraded = Runtime(self.f.root / "home", config=self.r.config)
        self.addCleanup(upgraded.close)
        self.assertTrue(storage_ready(upgraded))
        self.assertEqual([row[2] for row in upgraded.db.execute("PRAGMA index_info(context_delivery_owner)")],
                         ["project", "conversation", "agent", "created"])
        # Refresh the original connection's schema snapshot via a real
        # catalog statement before checking the upgraded access path there.
        self.assertTrue(db.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name='context_delivery_owner'").fetchone())
        self.assertTrue(storage_ready(self.r))
        self.assertEqual([tuple(row) for row in self.rows()], before)
        self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 27)
        self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='context_delivery_material'").fetchone())
        # A previous host may recreate the old index when it starts. The
        # current host should no longer issue DDL on every subsequent open.
        from agent_learning.context_dedup import migrate
        db.execute(legacy)
        cookie = db.execute("PRAGMA schema_version").fetchone()[0]
        migrate(self.r)
        self.assertEqual(db.execute("PRAGMA schema_version").fetchone()[0], cookie)

    def test_owner_index_install_preserves_a_custom_legacy_namesake(self):
        from agent_learning.context_dedup import migrate
        from agent_learning.context_storage import trim_owner_history

        db = self.r.db
        db.execute("DROP INDEX context_delivery_owner")
        db.execute("CREATE INDEX context_delivery_material ON context_delivery_cache(revision)")
        migrate(self.r)
        self.assertEqual([r[2] for r in db.execute("PRAGMA index_info(context_delivery_material)")], ["revision"])
        for table, limit in (("events", 256), ("work_notice_delivery", -1), ("context_delivery_cache", 0)):
            with self.assertRaises(ValueError):
                trim_owner_history(db, table, self.p, "reader", "", limit)

    def test_host_task_epoch_and_ephemeral_boundaries_are_visible(self):
        for host in ("codex", "antigravity", "dsh"):
            with self.subTest(host=host):
                r = Runtime(self.f.root / "home", host=host, config=self.r.config)
                try:
                    owner = self.owner(runtime=r, conversation=r.host_conversation("metadata"), epoch=8,
                                       delivery="ephemeral")
                    owner.flush(output="metadata")
                    row = self.rows()[-1]
                    self.assertEqual(row["host_scope"], r.host_scope)
                    self.assertEqual(row["context_epoch"], 8)
                    self.assertEqual(row["delivery"], "ephemeral")
                    self.assertEqual(row["task_id"], self.r.task(self.p, self.f.conversation)["id"])
                finally:
                    r.close()

    def test_malformed_lines_are_not_complete_cards(self):
        text = '[工作历史] {"memory_id": "truncated"\nplain text\n{"unrelated":1}'
        self.assertEqual(describe(text)["cards"], [])


if __name__ == "__main__":
    unittest.main()
