"""Corrupt optional schedules cannot disable public reads or starve checks."""
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from agent_learning.mcp import Server
from agent_learning.runtime import Runtime


class WorkScheduleAuxiliaryTests(unittest.TestCase):
    def setUp(self):
        area = Path(__file__).resolve().parents[1] / "build/local/f64p/tests"
        area.mkdir(parents=True, exist_ok=True)
        temporary = tempfile.TemporaryDirectory(dir=area)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        for name in ("tmp", "home", "codex", "runtime-releases", "project"):
            (self.root / name).mkdir()
        self.workspace = self.root / "project"
        (self.workspace / ".git").mkdir()
        environment = patch.dict(os.environ, {"ALP_HOME": str(self.root / "home"),
            "ALP_CONFIG": str(self.root / "config.json"), "ALP_RUNTIME_STORE": str(self.root / "runtime-releases"),
            "CODEX_HOME": str(self.root / "codex"), "PYTHONDONTWRITEBYTECODE": "1",
            **{name: str(self.root / "tmp") for name in ("TMP", "TEMP", "TMPDIR")}})
        environment.start()
        self.addCleanup(environment.stop)
        self.config = {"admin": {"enabled": False}, "scheduler": {"enabled": False},
            "hindsight": {"enabled": False}, "injection_max_chars": 6000,
            "work_memory": {"max_items": 5, "max_context_chars": 1800}}
        self.runtime = Runtime(self.root / "home", config=self.config)
        self.addCleanup(lambda: self.runtime.close())
        self.project = self.runtime.project(self.workspace)
        self.runtime.task_update(self.project, "reader", "auxiliary schedule health", {"mode": "analysis"})
        self.handle = self.runtime.register_context(self.project, "reader")["context_handle"]
        self.server = Server(self.runtime, self.project, context_handle=self.handle, workspace=self.workspace)
        self.addCleanup(lambda: self.server.close())
        self.memories = []

    def seed(self, count, files=3):
        for index in range(count):
            paths = [self.workspace / ("item%d-%d.py" % (index, item)) for item in range(files)]
            for path in paths:
                path.write_text("original", encoding="utf-8")
            self.runtime.handle_hook({"hook_event_name": "PostToolUse", "session_id": "writer", "cwd": str(self.workspace),
                "tool_name": "apply_patch", "tool_use_id": "source%d" % index,
                "tool_input": "*** Begin Patch\n" + "".join("*** Update File: " + str(path) + "\n" for path in paths) + "*** End Patch",
                "tool_response": {"exit_code": 0, "output": "observed auxiliary source"}}, context_delivery=False)
            result = self.server.call("work_memory_search", {"file_path": str(paths[0]), "max_chars": 6000})
            self.assertEqual(len(result["items"]), 1)
            self.memories.append((result["items"][0]["memory_id"], paths))

    def authority(self):
        tables = ("events", "tasks", "task_snapshots", "operations", "knowledge", "active")
        return hashlib.sha256(json.dumps({table: [tuple(row) for row in self.runtime.db.execute(
            "SELECT * FROM " + table + " ORDER BY rowid")] for table in tables}, sort_keys=True).encode()).hexdigest()

    def updates(self):
        return self.runtime.work_exposure_updates(self.project, "reader", workspace=self.workspace)

    def seed_partial_receipt(self):
        self.seed_partial_receipts(1)
        return self.memories[0]

    def seed_partial_receipts(self, count):
        self.seed(count, files=3)
        for memory, paths in self.memories:
            row = self.runtime.db.execute("SELECT file_states FROM work_file_check_schedule WHERE memory_id=?",
                                          (memory,)).fetchone()
            saved = json.loads(row[0])
            self.assertEqual(len(saved), 3)
            del saved[next(key for key in saved if key.endswith(":" + paths[2].name))]
            self.runtime.db.execute("UPDATE work_file_check_schedule SET file_states=? WHERE memory_id=?",
                                    (json.dumps(saved), memory))

    def tool_context(self, *, query="", raw=None):
        return self.runtime._context(self.project, "reader", query=query, workspace=self.workspace,
                                     raw=raw, tool_only=True)

    def legacy_gap(self, *, old_task=False):
        if old_task:
            task = self.runtime.task_update(self.project, "writer", "old unrelated work")
            path = self.workspace / "item0-0.py"
            path.write_text("original", encoding="utf-8")
            payload = {"tool_name": "apply_patch", "tool_input": "*** Begin Patch\n*** Update File: " +
                       path.name + "\n*** End Patch", "tool_response": {"output": "old operation"}}
            with self.runtime.transaction():
                event, _ = self.runtime._event(self.project, "writer", "PostToolUse", payload,
                    task_id=task["id"], task_revision=task["revision"], outcome="unknown")
                self.runtime._work_capture_event(self.project, event["id"], self.workspace, raw=payload)
            source, = self.server.call("work_memory_search", {"file_path": str(path), "max_chars": 6000})["items"]
            self.assertEqual(source["state"], "unknown")
            memory = source["memory_id"]
        else:
            self.seed(1, files=1)
            memory, (path,) = self.memories[0]
        self.runtime.db.execute("UPDATE work_file_check_schedule SET file_states='{}',primary_checkout=NULL "
                                "WHERE memory_id=?", (memory,))
        return memory, path

    def test_legacy_warning_remembers_each_checkout_without_claiming_file_identity(self):
        memory, path = self.legacy_gap()
        other = self.root / "checkout-b"
        other.mkdir()
        sql = "SELECT file_state FROM work_exposures WHERE memory_id=?"
        baseline = self.runtime.db.execute(sql, (memory,)).fetchone()[0]
        self.assertIn(memory, self.tool_context())
        with patch.object(self, "workspace", other):
            self.runtime.config["work_memory"]["max_context_chars"] = 128
            self.assertNotIn(memory, self.tool_context())
            self.runtime.config["work_memory"]["max_context_chars"] = 600
            self.assertIn(memory, self.tool_context())
        self.reopen()
        for _ in range(3):
            self.assertNotIn(memory, self.tool_context())
            with patch.object(self, "workspace", other):
                self.assertNotIn(memory, self.tool_context())
        self.assertEqual(self.runtime.db.execute(sql, (memory,)).fetchone()[0], baseline)
        primary, states = self.runtime.db.execute("SELECT primary_checkout,file_states FROM work_file_check_schedule "
                                                  "WHERE memory_id=?", (memory,)).fetchone()
        self.assertIsNone(primary)
        self.assertEqual(list(json.loads(states)), ["legacy:" + path.name])
        self.assertIn(memory, self.runtime._context(self.project, "reader", query="continue",
                                                    workspace=self.workspace, compact=True))
        self.assertNotIn(memory, self.tool_context())

    def test_prior_task_unknown_write_waits_for_focus_after_first_identity_warning(self):
        memory, path = self.legacy_gap(old_task=True)
        self.assertIn(memory, self.tool_context())
        other = self.root / "checkout-b"
        other.mkdir()
        with patch.object(self, "workspace", other):
            self.assertNotIn(memory, self.tool_context(query="continue"))
            self.assertNotIn(memory, self.tool_context(query="test-" + path.name))
            self.assertIn(memory, self.tool_context(query=path.name))
            self.assertNotIn(memory, self.tool_context(query=path.name))
        self.assertNotIn(memory, self.runtime._context(self.project, "reader", query="continue",
                                                       workspace=self.workspace, compact=True))
        self.assertIn(memory, self.tool_context(raw={"tool_name": "Read", "tool_input": {"file_path": str(path)}}))
        self.assertNotIn(memory, self.tool_context())

    def test_gap_views_expire_on_fingerprint_change_corruption_or_eviction(self):
        from agent_learning.work_notice_delivery import MAX_FILE_VIEWS, identity_receipt
        memory, path = self.legacy_gap()
        db = self.runtime.db
        sql = "SELECT uncertainty_token FROM work_file_check_schedule WHERE memory_id=?"
        self.assertIn(memory, self.tool_context())
        for index in range(MAX_FILE_VIEWS):
            other = self.root / ("checkout-%s" % index)
            other.mkdir()
            with patch.object(self, "workspace", other):
                self.assertIn(memory, self.tool_context())
                self.assertNotIn(memory, self.tool_context())
        token = db.execute(sql, (memory,)).fetchone()[0]
        self.assertEqual(len(identity_receipt(token)[3]), MAX_FILE_VIEWS)
        self.assertIn(memory, self.tool_context(), "the oldest checkout was evicted")
        token = db.execute(sql, (memory,)).fetchone()[0]
        for damaged in (token + ",", token + "," + "0" * 64, token[:-1], token + "\n"):
            db.execute("UPDATE work_file_check_schedule SET uncertainty_token=? WHERE memory_id=?", (damaged, memory))
            self.assertIn(memory, self.tool_context())
            self.assertNotIn(memory, self.tool_context())
        db.execute("UPDATE work_exposures SET file_state=? WHERE memory_id=?",
                   (json.dumps({path.name: "a" * 64}), memory))
        self.assertIn(memory, self.tool_context())
        self.assertNotIn(memory, self.tool_context())

    def test_single_checkout_v1_gap_is_valid_only_in_the_original_view(self):
        from agent_learning.runtime import digest
        from agent_learning.work_files import checkout_key
        from agent_learning.work_memory import _exposure_task_key
        memory, _ = self.legacy_gap()
        db = self.runtime.db
        rev, version, files = db.execute("SELECT revision,source_version,file_state FROM work_exposures "
                                         "WHERE memory_id=?", (memory,)).fetchone()
        facts = digest([self.runtime.session_epoch(), checkout_key(self.workspace), memory, rev, version,
                        json.loads(files)])
        task = digest(_exposure_task_key(self.runtime.task(self.project, "reader")))
        token = f"identity:{facts}:{task}:0"
        db.execute("UPDATE work_file_check_schedule SET uncertainty_token=? WHERE memory_id=?", (token, memory))
        self.assertNotIn(memory, self.tool_context())
        other = self.root / "other"
        other.mkdir()
        with patch.object(self, "workspace", other):
            self.assertIn(memory, self.tool_context())
            self.assertNotIn(memory, self.tool_context())

    def test_checkout_gap_dedup_never_covers_a_known_file_transition(self):
        memory, paths = self.seed_partial_receipt()
        other = self.root / "checkout-b"
        other.mkdir()
        self.assertIn(memory, self.tool_context())
        with patch.object(self, "workspace", other):
            self.assertIn(memory, self.tool_context())
        self.assertNotIn(memory, self.tool_context())
        with patch.object(self, "workspace", other):
            self.assertNotIn(memory, self.tool_context())
        paths[0].write_text("new contents after switching back", encoding="utf-8")
        changed = self.tool_context()
        self.assertIn(memory, changed)
        self.assertIn(paths[0].name, changed)
        self.assertIn('"file_version_changed":true', changed)
        self.assertNotIn(memory, self.tool_context())

    def test_current_task_contract_revision_rechecks_the_gap(self):
        memory, _ = self.legacy_gap()
        self.assertIn(memory, self.tool_context())
        task = self.runtime.task(self.project, "reader")
        revised = self.runtime.task_update(self.project, "reader", "updated review target", {"mode": "analysis"})
        self.assertEqual(revised["id"], task["id"])
        self.assertGreater(revised["revision"], task["revision"])
        self.assertIn(memory, self.tool_context())
        self.assertNotIn(memory, self.tool_context())

    def test_identity_gaps_share_wording_but_keep_independent_receipts_and_baselines(self):
        self.seed_partial_receipts(9)
        db = self.runtime.db
        self.runtime.config["work_memory"].update(max_items=3, max_context_chars=600)
        sql = "SELECT memory_id,file_state FROM work_exposures WHERE conversation='reader' ORDER BY memory_id"
        before = db.execute(sql).fetchall()
        shown = []
        for _ in range(3):
            text = self.tool_context()
            self.assertLessEqual(len(text), 600)
            self.assertNotIn("item", text)
            self.assertEqual(text.count("[工作历史] "), 1)
            card = json.loads(text.split("[工作历史] ")[1])
            self.assertTrue(card["source_files_unverified"] and card["read_required"])
            self.assertNotIn("files", card)
            self.assertEqual(len(card["related_memories"]), 2)
            shown.extend(m["memory_id"] for m in [card, *card["related_memories"]])
        self.assertCountEqual(shown, [m for m, _ in self.memories])
        self.assertEqual(self.tool_context(), "")
        self.assertEqual(before, db.execute(sql).fetchall())
        receipts = db.execute("SELECT COUNT(DISTINCT uncertainty_token) FROM work_file_check_schedule "
                              "WHERE conversation='reader' AND uncertainty_token LIKE 'identity:%'").fetchone()
        self.assertEqual(receipts[0], 9)
        for row in db.execute("SELECT cards FROM context_output_observations WHERE conversation='reader'"):
            entry, = json.loads(row[0])
            self.assertEqual((entry["member_count"], entry["file_warning"]), (3, "identity_missing"))
            self.assertNotIn("file_state_digest", entry)
        # A later transition on one of the checked files belongs only to its own source.
        affected = shown[1]
        path = dict(self.memories)[affected][0]
        path.write_text("new evidence", encoding="utf-8")
        notice = self.tool_context()
        self.assertIn(affected, notice)
        self.assertIn(path.name, notice)
        self.assertNotIn("related_memories", notice)

    def test_tight_budget_keeps_undisplayed_identity_warnings_pending(self):
        self.seed_partial_receipts(3)
        self.runtime.config["work_memory"]["max_context_chars"] = 380
        first = self.tool_context()
        self.assertNotIn("related_memories", first)
        shown = {m for m, _ in self.memories if m in first}
        self.assertEqual(len(shown), 1)
        rows = self.runtime.db.execute("SELECT memory_id FROM work_file_check_schedule WHERE conversation='reader' "
                                       "AND uncertainty_token LIKE 'identity:%'")
        self.assertEqual({row[0] for row in rows}, shown)
        self.runtime.config["work_memory"]["max_context_chars"] = 600
        second = self.tool_context()
        self.assertEqual({m for m, _ in self.memories if m in second}, {m for m, _ in self.memories} - shown)
        self.assertEqual(self.tool_context(), "")

    def test_gap_grouping_cannot_mix_risks_known_transitions_or_evidence_levels(self):
        from agent_learning.work_notice_delivery import recheck_identity
        item = dict(type="work_summary", state="model_reported", completion="complete",
                    file_state_changed=True, file_state_unverified=True, source_version="same",
                    _same_exposed_source=True, _uncertainty_token="identity:observed",
                    file_observation={"reason": "file_identity_unavailable"},
                    coverage={"full_original_available": True}, _changed_file_paths=[])
        card = dict(reference_role="source_update", source_files_unverified=True, read_required=True,
                    state="model_reported", validation_level="model_reported")
        identity = recheck_identity(item, card, group_gaps=True)
        self.assertIsNotNone(identity)
        self.assertIsNone(recheck_identity(item, card))  # No ephemeral batching.
        for update in ({"source_changed": True}, {"pending_counterexample_count": 1},
                       {"_changed_file_paths": ["observed.py"]}, {"_source_risk_kind": "source_failed"},
                       {"_same_exposed_source": False}, {"_uncertainty_token": None},
                       {"published_knowledge_risk": ["revoked"]}, {"candidate_reference_risk": True}):
            with self.subTest(update=update):
                self.assertIsNone(recheck_identity({**item, **update}, card, group_gaps=True))
        self.assertNotEqual(identity, recheck_identity(dict(item, coverage={"truncated": True}),
                                                      card, group_gaps=True))
        for update in ({"state": "unknown", "validation_level": "tool_observed"},
                       {"task_binding_known": False}, {"files": [{"path": "current.py"}]}):
            self.assertNotEqual(identity, recheck_identity(item, {**card, **update}, group_gaps=True))

    def test_unchanged_legacy_warning_does_not_repeat_on_progress_writes(self):
        memory, _ = self.seed_partial_receipt()
        first = self.tool_context()
        self.assertIn(memory, first)
        self.assertNotIn("item0-", first)
        row = self.runtime.db.execute("SELECT cards FROM context_output_observations WHERE conversation='reader' "
                                      "ORDER BY created DESC LIMIT 1").fetchone()
        notice = json.loads(row[0])[0]
        self.assertEqual(notice["file_warning"], "identity_missing")
        self.assertNotIn("file_state_digest", notice)
        self.assertNotIn(memory, self.tool_context())
        before = self.runtime.task(self.project, "reader")
        self.runtime.task_update(self.project, "reader", before["goal"], {"mode": "analysis", "result": "progress"})
        after = self.runtime.task(self.project, "reader")
        self.assertEqual(after["revision"], before["revision"])
        self.assertGreater(after["write_version"], before["write_version"])
        self.assertNotIn(memory, self.tool_context())

    def test_verified_identity_recovery_rearms_the_same_future_gap(self):
        memory, paths = self.seed_partial_receipt()
        sql = "SELECT file_states FROM work_file_check_schedule WHERE memory_id=?"
        partial = self.runtime.db.execute(sql, (memory,)).fetchone()[0]
        self.assertIn(memory, self.tool_context())
        self.assertNotIn(memory, self.tool_context())

        self.server.call("work_memory_search", {"file_path": str(paths[0]), "max_chars": 6000})
        self.assertEqual(len(json.loads(self.runtime.db.execute(sql, (memory,)).fetchone()[0])), 3)
        self.assertNotIn(memory, self.tool_context())

        self.runtime.db.execute("UPDATE work_file_check_schedule SET file_states=? WHERE memory_id=?", (partial, memory))
        self.assertIn(memory, self.tool_context())
        self.assertNotIn(memory, self.tool_context())

    def test_unknown_legacy_path_cannot_hide_change_to_another_known_file(self):
        memory, paths = self.seed_partial_receipt()
        self.assertIn(memory, self.tool_context())
        paths[0].write_text("changed after initial identity warning", encoding="utf-8")
        notice = self.tool_context()
        self.assertIn(memory, notice)
        self.assertIn(paths[0].name, notice)
        self.assertIn('"file_version_changed":true', notice)
        self.assertNotIn(memory, self.tool_context())

    def test_pathless_legacy_notice_tracks_known_changes_without_accepting_hidden_files(self):
        memory, paths = self.seed_partial_receipt()
        self.runtime.config["work_memory"]["max_context_chars"] = 420
        self.assertIn(memory, self.tool_context())
        before = self.runtime.db.execute("SELECT file_state FROM work_exposures WHERE memory_id=?", (memory,)).fetchone()[0]
        original = paths[0].stat()
        paths[0].write_text("revision one", encoding="utf-8")
        changed = paths[0].stat()
        first = self.tool_context()
        self.assertIn('"file_version_changed":true', first)
        self.assertNotIn(paths[0].name, first)
        self.assertNotIn(memory, self.tool_context())
        paths[0].write_text("original", encoding="utf-8")
        os.utime(paths[0], ns=(original.st_atime_ns, original.st_mtime_ns))
        self.assertNotIn(memory, self.tool_context())
        paths[0].write_text("revision one", encoding="utf-8")
        os.utime(paths[0], ns=(changed.st_atime_ns, changed.st_mtime_ns))
        self.assertIn(memory, self.tool_context())
        self.assertNotIn(memory, self.tool_context())
        paths[1].unlink()
        self.assertIn(memory, self.tool_context())
        self.assertNotIn(memory, self.tool_context())
        self.assertEqual(self.runtime.db.execute("SELECT file_state FROM work_exposures WHERE memory_id=?",
                                               (memory,)).fetchone()[0], before)
        self.runtime.config["work_memory"]["max_context_chars"] = 900
        self.assertIn(paths[0].name, self.tool_context())

    def test_same_task_compaction_restores_legacy_warning_once_when_it_fits(self):
        memory, _ = self.seed_partial_receipt()
        self.assertIn(memory, self.tool_context())
        def compact():
            return self.runtime._context(self.project, "reader", query="continue", workspace=self.workspace, compact=True)
        self.assertIn(memory, compact())
        self.assertNotIn(memory, self.tool_context())
        self.runtime.config["work_memory"]["max_context_chars"] = 128
        self.assertNotIn(memory, compact())
        self.runtime.config["work_memory"]["max_context_chars"] = 600
        self.assertIn(memory, self.tool_context())
        self.assertNotIn(memory, self.tool_context())

    def test_passive_legacy_warning_after_switch_waits_for_explicit_file_focus(self):
        memory, paths = self.seed_partial_receipt()
        self.assertIn(memory, self.tool_context())
        self.runtime.task_update(self.project, "reader", "another target", new_task=True)
        self.assertNotIn(memory, self.tool_context())
        self.assertIn(memory, self.tool_context(raw={"tool_name": "Read", "tool_input": {"file_path": str(paths[2])}}))
        self.assertNotIn(memory, self.tool_context())

    def test_upgrade_does_not_resend_old_hook_gaps_to_an_unrelated_task(self):
        self.seed(4)
        db = self.runtime.db
        for memory, paths in self.memories:
            primary, encoded = db.execute("SELECT primary_checkout,file_states FROM work_file_check_schedule "
                                          "WHERE memory_id=?", (memory,)).fetchone()
            files = json.loads(encoded)
            name = paths[2].name
            gap = files.pop(primary + ":" + name)
            files["legacy:" + name] = {"status": "unknown", "fingerprint": gap["fingerprint"]}
            db.execute("UPDATE work_file_check_schedule SET file_states=?,uncertainty_token=? WHERE memory_id=?",
                       (json.dumps(files), hashlib.sha256(memory.encode()).hexdigest(), memory))
        db.execute("UPDATE work_exposures SET method='hook'")
        self.runtime.task_update(self.project, "reader", "unrelated work", new_task=True)
        exposed = db.execute("SELECT * FROM work_exposures ORDER BY memory_id").fetchall()
        self.assertEqual(self.tool_context(), "")
        self.assertEqual(exposed, db.execute("SELECT * FROM work_exposures ORDER BY memory_id").fetchall())

        (focused, paths), (changed, other), (missing, _), (foreign, _) = self.memories
        self.assertIn(focused, self.tool_context(query=paths[2].name))
        self.assertNotIn(focused, self.tool_context(query=paths[2].name))
        other[0].write_text("a newer version", encoding="utf-8")
        self.assertIn(changed, self.tool_context())
        db.execute("UPDATE work_file_check_schedule SET uncertainty_token=NULL WHERE memory_id=?", (missing,))
        db.execute("UPDATE work_file_check_schedule SET primary_checkout=NULL WHERE memory_id=?", (foreign,))
        notice = self.tool_context()
        self.assertIn(missing, notice)
        self.assertIn(foreign, notice)

    def reopen(self):
        self.server.close()
        self.runtime.close()
        self.runtime = Runtime(self.root / "home", config=self.config)
        self.server = Server(self.runtime, self.project, context_handle=self.handle, workspace=self.workspace)

    def test_half_json_delivery_receipt_recovers_via_bound_mcp_without_changing_authority(self):
        self.seed(1)
        memory, paths = self.memories[0]
        authority = self.authority()
        self.runtime.db.execute("UPDATE work_file_check_schedule SET file_states=?", ('{"half":',))
        found = self.server.call("work_memory_search", {"file_path": str(paths[0]), "max_chars": 6000})
        self.assertEqual(found["items"][0]["memory_id"], memory)
        repaired = json.loads(self.runtime.db.execute("SELECT file_states FROM work_file_check_schedule").fetchone()[0])
        self.assertEqual(len(repaired), 3)
        self.assertEqual(self.authority(), authority)
        self.assertEqual(self.updates(), [])

    def test_malformed_primary_and_partial_state_preserve_other_delivered_baselines(self):
        self.seed(1)
        memory, paths = self.memories[0]
        before = json.loads(self.runtime.db.execute("SELECT file_state FROM work_exposures").fetchone()[0])
        self.runtime.db.execute("UPDATE work_file_check_schedule SET file_states=?,primary_checkout=?", ('{"invalid":42}', 12))
        self.server.call("work_memory_search", {"file_path": str(paths[0]), "max_chars": 6000})
        after = json.loads(self.runtime.db.execute("SELECT file_state FROM work_exposures").fetchone()[0])
        self.assertEqual(after, before)
        self.assertEqual(len(after), 3)

    def test_partial_auxiliary_state_cannot_drop_hidden_delivered_file_baselines(self):
        self.seed(1, files=6)
        memory, paths = self.memories[0]
        for path in paths[3:]:
            self.server.call("work_memory_search", {"file_path": str(path), "max_chars": 6000})
        before = json.loads(self.runtime.db.execute("SELECT file_state FROM work_exposures").fetchone()[0])
        self.assertEqual(len(before), 6)
        saved = json.loads(self.runtime.db.execute("SELECT file_states FROM work_file_check_schedule").fetchone()[0])
        saved = dict(list(saved.items())[:1])
        self.runtime.db.execute("UPDATE work_file_check_schedule SET file_states=?", (json.dumps(saved),))
        self.server.call("work_memory_search", {"file_path": str(paths[0]), "max_chars": 6000})
        after = json.loads(self.runtime.db.execute("SELECT file_state FROM work_exposures").fetchone()[0])
        self.assertEqual(after, before)

    def test_delivery_write_failure_cannot_acknowledge_after_half_json_repair(self):
        self.seed(1)
        memory, paths = self.memories[0]
        self.runtime.db.execute("UPDATE work_file_check_schedule SET file_states=?", ('{"half":',))
        before = [tuple(row) for row in self.runtime.db.execute("SELECT * FROM work_exposures")]
        self.runtime.db.execute("CREATE TRIGGER fail_aux BEFORE UPDATE OF file_states ON work_file_check_schedule "
                                "BEGIN SELECT RAISE(FAIL,'synthetic'); END")
        paths[0].write_text("changed but the optional receipt storage is unavailable", encoding="utf-8")
        self.server.call("work_memory_search", {"file_path": str(paths[0]), "max_chars": 6000})
        self.assertEqual([tuple(row) for row in self.runtime.db.execute("SELECT * FROM work_exposures")], before)
        self.assertEqual(self.runtime.db.execute("SELECT file_states FROM work_file_check_schedule").fetchone()[0], '{"half":')

    def test_text_rank_does_not_break_public_hook_or_hide_changed_file(self):
        self.seed(2)
        memory, paths = self.memories[0]
        paths[0].write_text("changed under a nonnumeric schedule rank", encoding="utf-8")
        self.runtime.db.execute("UPDATE work_file_check_schedule SET last_checked='NaN' WHERE memory_id=?", (memory,))
        response = self.runtime.handle_hook({"hook_event_name": "UserPromptSubmit", "session_id": "reader", "cwd": str(self.workspace),
            "turn_id": "rank-health", "prompt": "continue auxiliary health"})
        self.assertIn(memory, json.dumps(response))

    def test_bad_ranks_are_fair_across_restart_with_256_file_callback_limit(self):
        self.seed(100)
        memory, paths = self.memories[0]  # Oldest row: tie order alone must not privilege it.
        before = self.authority()
        from agent_learning.work_memory import current_file_version
        for rank in ("NaN", -1e300, 1e300, float("inf")):
            with self.subTest(rank=rank):
                self.runtime.db.execute("UPDATE work_file_check_schedule SET last_checked=0")
                self.runtime.db.execute("UPDATE work_file_check_schedule SET last_checked=? WHERE memory_id=?", (rank, memory))
                paths[0].write_text("changed under malformed rank " + str(rank), encoding="utf-8")
                with patch("agent_learning.work_memory.current_file_version", wraps=current_file_version) as observed:
                    first = self.updates()
                    self.assertLessEqual(observed.call_count, 256)
                self.reopen()
                with patch("agent_learning.work_memory.current_file_version", wraps=current_file_version) as observed:
                    second = self.updates()
                    self.assertLessEqual(observed.call_count, 256)
                self.assertIn(memory, {item["memory_id"] for item in first + second})
        self.assertEqual(self.authority(), before)

    def test_schedule_select_excludes_ten_thousand_orphans_with_indexed_identity_probes(self):
        self.seed(2)
        self.runtime.db.executemany("INSERT INTO work_file_check_schedule(project,conversation,agent,memory_id) VALUES(?,?,?,?)",
            ((self.project, "reader", "", "orphan-%d" % index) for index in range(10_000)))
        statements, steps = [], [0]
        self.runtime.db.set_trace_callback(statements.append)
        self.runtime.db.set_progress_handler(lambda: steps.__setitem__(0, steps[0] + 1) or 0, 100)
        self.updates()
        self.runtime.db.set_trace_callback(None)
        self.runtime.db.set_progress_handler(None, 0)
        selects = [query for query in statements if query.startswith("SELECT memory_id,last_checked")]
        self.assertEqual(len(selects), 1)
        self.assertIn("memory_id IN (", selects[0])
        self.assertLess(steps[0] * 100, 20_000)
        plan = [row[3] for row in self.runtime.db.execute("EXPLAIN QUERY PLAN " + selects[0])]
        self.assertTrue(any("memory_id=?" in detail for detail in plan), plan)

    def test_rebase_failure_preserves_core_and_advances_bounded_fallback(self):
        self.seed(3)
        self.runtime.db.execute("UPDATE work_file_check_schedule SET last_checked=1e300")
        before = self.authority()
        core = [tuple(row) for row in self.runtime.db.execute("SELECT * FROM work_exposures ORDER BY memory_id")]
        self.runtime.db.execute("CREATE TRIGGER fail_rank BEFORE UPDATE OF last_checked ON work_file_check_schedule "
                                "BEGIN SELECT RAISE(FAIL,'synthetic'); END")
        with patch("agent_learning.work_memory.WORK_EXPOSURE_CALLBACK_FILE_LIMIT", 3):
            self.updates()
            first = self.runtime._work_file_check_fallback[(self.project, "reader", "")]
            self.updates()
            second = self.runtime._work_file_check_fallback[(self.project, "reader", "")]
        self.assertGreater(second, first)
        self.assertEqual(self.authority(), before)
        self.assertEqual([tuple(row) for row in self.runtime.db.execute("SELECT * FROM work_exposures ORDER BY memory_id")], core)
        self.runtime.db.execute("DROP TRIGGER fail_rank")
        self.updates()
        self.assertNotIn((self.project, "reader", ""), self.runtime._work_file_schedule_failures)


if __name__ == "__main__":
    unittest.main()
