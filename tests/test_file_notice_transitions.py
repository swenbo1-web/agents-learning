"""A compact file warning covers only the transition actually shown."""
import json
import unittest

from agent_learning.runtime import encode
from tests import test_work_notice_focus as fixtures


class FileNoticeTransitionTests(unittest.TestCase):
    setUp = fixtures.WorkNoticeFocusTests.setUp
    change = fixtures.WorkNoticeFocusTests.change
    restore = fixtures.WorkNoticeFocusTests.restore
    item = fixtures.WorkNoticeFocusTests.item
    cards = staticmethod(fixtures.WorkNoticeFocusTests.cards)
    observed_write = fixtures.WorkNoticeFocusTests.observed_write
    old_summary = fixtures.WorkNoticeFocusTests.old_summary
    exposure = fixtures.WorkNoticeFocusTests.exposure
    context = fixtures.WorkNoticeFocusTests.context

    def test_same_unavailable_snapshot_keeps_all_ids_and_only_visible_paths(self):
        self.r.config["work_memory"]["max_items"] = 4
        sources = [self.observed_write(*self.original) for _ in range(4)]
        previous = [self.exposure(source) for source in sources]
        for path in self.original:
            (self.workspace / path).unlink()
        first, = self.context()
        self.assertTrue(first["read_required"])
        self.assertTrue(first["source_files_unverified"])
        self.assertNotIn("summary", first)
        observed, = json.loads(self.r.db.execute("SELECT cards FROM context_output_observations "
            "WHERE project=? AND conversation=? ORDER BY rowid DESC LIMIT 1", (self.p, self.conversation)).fetchone()[0])
        self.assertEqual((observed["kind"], observed["member_count"]), ("file_update", 4))
        self.assertNotIn("file_state_digest", observed)
        self.assertEqual(observed["file_warning"], "unverified")
        self.assertEqual({first["memory_id"], *(m["memory_id"] for m in first["related_memories"])},
                         {s["memory_id"] for s in sources})
        shown = {item["path"] for item in first["files"]}
        self.assertEqual(len(shown), 2)
        for source, baseline in zip(sources, previous):
            current = self.exposure(source)
            self.assertEqual({key for key in baseline if baseline[key] != current[key]}, shown)
        second, = self.context(1)
        self.assertEqual({s["path"] for s in second["files"]}, self.original.keys() - shown)
        self.assertEqual(len(second["related_memories"]), 3)
        self.assertEqual(self.context(2), [])
        self.restore("alpha.py")
        restored = self.context(3)
        self.assertTrue(restored)
        self.assertTrue(all(c["title"] == "关联文件观察状态变化" for c in restored))

    def test_unavailable_updates_never_hide_a_different_tail_or_more_than_four_ids(self):
        self.r.config["work_memory"]["max_items"] = 7
        self.r.config["work_memory"]["max_context_chars"] = 2400
        self.change("delta.py", "fourth file")
        previous = self.observed_write("alpha.py", "beta.py", "delta.py")
        shared = [self.observed_write(*self.original) for _ in range(5)]
        for path in (*self.original, "delta.py"):
            (self.workspace / path).unlink()
        cards = self.context()
        groups = [{card["memory_id"], *(m["memory_id"] for m in card.get("related_memories", []))}
                  for card in cards]
        self.assertIn({previous["memory_id"]}, groups)
        self.assertEqual(sorted(map(len, groups)), [1, 1, 4])
        self.assertEqual(set.union(*groups), {s["memory_id"] for s in [*shared, previous]})

    def test_coalescing_must_not_confirm_an_id_that_did_not_fit(self):
        sources = [self.observed_write("beta.py") for _ in range(4)]
        previous = {s["memory_id"]: self.exposure(s) for s in sources}
        (self.workspace / "beta.py").unlink()
        self.r.config["work_memory"]["max_context_chars"] = 550
        card, = self.context()
        self.assertTrue(card.get("files"))
        shown = {card["memory_id"], *(m["memory_id"] for m in card.get("related_memories", []))}
        self.assertGreater(len(shown), 1)
        self.assertLess(len(shown), len(sources))
        for s in sources:
            self.assertEqual(self.exposure(s) != previous[s["memory_id"]], s["memory_id"] in shown)
        self.r.config["work_memory"]["max_context_chars"] = 1800
        follow, = self.context(1)
        self.assertEqual({follow["memory_id"], *(m["memory_id"] for m in follow.get("related_memories", []))},
                         previous.keys() - shown)
        self.assertEqual(self.context(2), [])

    def test_mixed_unavailable_updates_keep_other_source_risks_separate(self):
        a, b, risk = [self.observed_write("alpha.py", "gamma.py") for _ in range(3)]
        self.r.db.execute("UPDATE events SET payload=? WHERE id=?",
            (encode({"tool_response": "different source"}), risk["event"]["id"]))
        (self.workspace / "gamma.py").unlink()
        self.change("alpha.py", "current revision")
        result = self.context()
        self.assertEqual(len(result), 2)
        changed, = [c for c in result if c.get("source_changed")]
        self.assertEqual(changed["memory_id"], risk["memory_id"])
        self.assertNotIn("related_memories", changed)
        shared, = [c for c in result if not c.get("source_changed")]
        self.assertTrue(shared["source_files_unverified"] and shared["file_version_changed"])
        self.assertEqual({shared["memory_id"], shared["related_memories"][0]["memory_id"]},
                         {a["memory_id"], b["memory_id"]})

    def test_old_failure_does_not_replay_a_pathless_verified_change(self):
        source = self.old_summary(failed_step=True)
        baseline = self.exposure(source)
        self.change("alpha.py", "new version")
        first, = self.context()
        self.assertTrue(first["file_version_changed"])
        self.assertTrue(first["read_required"])
        self.assertNotIn("files", first)
        self.assertEqual(self.context(1), [])
        self.assertEqual(self.context(2, delivery="ephemeral"), [first])
        self.assertEqual(self.context(3, compact=True), [first])
        self.assertEqual(self.context(4), [])
        self.change("alpha.py", "another new version")
        self.assertEqual(self.context(5), [first])
        self.assertEqual(self.context(6), [])
        self.assertEqual(self.exposure(source), baseline)
        self.r.config["work_memory"]["max_context_chars"] = 600
        shown, = self.context(7)
        self.assertEqual([file["path"] for file in shown["files"]], ["alpha.py"])
        self.assertNotEqual(self.exposure(source), baseline)

    def test_pathless_change_does_not_hide_a_new_source_risk(self):
        source = self.old_summary(failed_step=True)
        self.change("alpha.py", "new version")
        self.assertTrue(self.context())
        self.assertEqual(self.context(1), [])
        self.r.db.execute("UPDATE events SET payload=? WHERE id=?",
            (encode({"tool_response": "revised source"}), source["event"]["id"]))
        warning, = self.context(2)
        self.assertTrue(warning["source_changed"])
        self.assertNotIn("summary", warning)

    def test_fourth_file_change_breaks_a_pathless_receipt(self):
        self.original["z.py"] = "initial"
        self.change("z.py", "initial")
        source = self.old_summary(failed_step=True)
        row = self.r.db.execute("SELECT * FROM work_memories WHERE id=?", (source["memory_id"],)).fetchone()
        tail = self.r._work_item(self.p, row, workspace=self.workspace, file_paths=["z.py"])
        self.r.work_record_exposure(self.p, self.conversation, [tail], method="mcp",
                                    workspace=self.workspace, task_state=self.task)
        baseline = self.exposure(source)
        self.assertEqual(len(baseline), 4)
        for name in ("alpha.py", "beta.py", "gamma.py"):
            self.change(name, "new version")
        first, = self.context()
        self.assertNotIn("files", first)
        self.assertEqual(self.context(1), [])
        self.change("z.py", "new tail version")
        self.assertEqual(self.context(2), [first])
        self.assertEqual(self.context(3), [])
        self.assertEqual(self.exposure(source), baseline)

    def test_mixed_warning_observes_each_hidden_file_independently(self):
        source = self.old_summary(failed_step=True)
        baseline = self.exposure(source)
        self.change("alpha.py", "new version")
        (self.workspace / "beta.py").unlink()
        first, = self.context()
        self.assertTrue(first["source_files_unverified"])
        self.assertTrue(first["file_version_changed"])
        self.assertNotIn("files", first)
        self.assertEqual(self.context(1), [])
        self.change("alpha.py", "another new version")
        self.assertEqual(self.context(2), [first])
        self.assertEqual(self.context(3), [])
        (self.workspace / "gamma.py").unlink()
        self.assertEqual(self.context(4), [first])
        self.assertEqual(self.context(5), [])
        self.assertEqual(self.exposure(source), baseline)

    def test_cropped_members_keep_their_own_changed_file(self):
        first = self.observed_write("alpha.py", "beta.py")
        second = self.observed_write("alpha.py", "beta.py")
        # Each reader has seen one of the two current file versions.
        self.change("beta.py", "updated beta")
        self.r.work_record_exposure(self.p, self.conversation, [self.item(first)],
                                    workspace=self.workspace, task_state=self.task)
        saved = self.root / "saved"
        beta = self.workspace / "beta.py"
        beta.rename(saved)
        self.restore("beta.py")
        self.change("alpha.py", "updated alpha")
        self.r.work_record_exposure(self.p, self.conversation, [self.item(second)],
                                    workspace=self.workspace, task_state=self.task)
        self.r.db.execute("UPDATE work_exposures SET created=1 WHERE memory_id=?", (first["memory_id"],))
        saved.replace(beta)
        self.r.config["work_memory"]["max_context_chars"] = 440
        baseline = self.exposure(first)
        card, = self.context()
        self.assertEqual(card["memory_id"], second["memory_id"])
        self.assertNotIn("related_memories", card)
        self.assertEqual([file["path"] for file in card["files"]], ["beta.py"])
        self.assertEqual(self.exposure(second), self.item(second)["file_state"])
        self.assertEqual(self.exposure(first), baseline)
        next_card, = self.context(31)
        self.assertEqual(next_card["memory_id"], first["memory_id"])
        self.assertEqual([file["path"] for file in next_card["files"]], ["alpha.py"])
        self.assertEqual(self.context(62), [])

    def test_return_to_missing_baseline_rearms_a_pathless_restoration(self):
        source = self.observed_write("alpha.py")
        path, saved = self.workspace / "alpha.py", self.root / "saved"
        path.rename(saved)
        self.assertTrue(self.context()[0]["source_files_unverified"])
        missing = self.exposure(source)
        saved.rename(path)
        self.r.config["work_memory"]["max_context_chars"] = 350
        first, = self.context(1)
        self.assertNotIn("files", first)
        self.assertEqual(self.context(2), [])
        path.rename(saved)
        self.assertEqual(self.context(3), [])
        saved.rename(path)
        self.assertEqual(self.context(4), [first])
        self.assertEqual(self.context(5), [])
        self.assertEqual(self.exposure(source), missing)
