"""Portable archives retain selected project evidence without runtime authority."""
import gzip
import hashlib
import json
import os
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from agent_learning import candidate_references as references
from agent_learning.antigravity import AntigravityAdapter
from agent_learning.candidate_review import commit_review, prepare_review
from agent_learning.runtime import ContractError, Runtime, digest, encode
from agent_learning.storage_archive_corrections import affected_archive_rows
from agent_learning.storage_project_archive import FORMAT, export_project_archive, restore_project_archive, verify_project_archive
from agent_learning.tool_event_input import SOURCE_FIELD


class ProjectArchiveTests(unittest.TestCase):
    def setUp(self):
        base = Path(__file__).resolve().parents[1] / "build/local/storage-project-archive"
        base.mkdir(parents=True, exist_ok=True)
        sandbox = tempfile.TemporaryDirectory(dir=base)
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name)
        self.home = self.root / "home"
        self.workspace = self.root / "workspace"
        self.other = self.root / "other"
        for root in (self.workspace, self.other):
            root.mkdir()
            (root / ".git").mkdir()
        environment = patch.dict(os.environ, {
            "ALP_HOME": str(self.home), "ALP_CONFIG": str(self.root / "config.json"),
            "ALP_RUNTIME_STORE": str(self.root / "runtime-releases"), "CODEX_HOME": str(self.root / "codex-home"),
            "TMP": str(self.root), "TEMP": str(self.root), "TMPDIR": str(self.root),
        })
        environment.start()
        self.addCleanup(environment.stop)
        temporary_root = patch.object(tempfile, "tempdir", str(self.root))
        temporary_root.start()
        self.addCleanup(temporary_root.stop)
        self.runtime = Runtime(self.home)
        self.addCleanup(self.runtime.close)
        self.project = self.runtime.project(self.workspace)
        self.other_project = self.runtime.project(self.other)
        self.archive = self.root / "archive.gz"

    def export(self):
        return export_project_archive(self.home, self.workspace, self.archive)

    def event(self, project, kind, payload):
        event, _ = self.runtime._event(project, "sample", kind, payload)
        return event

    def reported_counterexample(self, project, tag):
        runtime = self.runtime
        source, reader = tag + "-source", tag + "-reader"
        source_task = runtime.task_update(project, source, "Record a local calibration observation")
        event, _ = runtime._event(project, source, "Stop", {"last_assistant_message": "Verify fixture pressure."},
            task_id=source_task["id"], task_revision=source_task["revision"], outcome="reported")
        problem = runtime.feedback(project, source, "Observed fixture pressure", "operation", event_refs=[event["id"]])
        candidate = runtime.submit_candidate(project, problem_id=problem["id"], problem_revision=problem["revision"],
            title="Fixture pressure " + tag, content="Compare the pressure only after calibration",
            category="operation", applicability="This fixture only", limitations="Reported observation",
            evidence_refs=[event["id"]], validation_level="reported")
        policy = references.policy(runtime, project)
        if not policy["enabled"]:
            references.configure(runtime, project, True, policy["version"])
        task = runtime.task_update(project, reader, "Independently check fixture pressure")
        handle = runtime.register_context(project, reader)["context_handle"]
        identity = candidate["candidate_id"]
        version = references.assess(runtime, project, identity)["reference_version"]
        references.read(runtime, project, handle, identity, version)
        result = references.feedback(runtime, project, handle, identity, version,
            summary="Independent fixture reading contradicts the observation", idempotency_key="archive-test-" + tag,
            expected_task_id=task["id"], expected_task_revision=task["revision"])
        self.assertNotEqual(result["problem_id"], problem["id"])
        self.assertEqual(references.assess(runtime, project, identity)["reason"], "candidate_disputed")
        return result

    def replace_archive_db(self, manifest, database):
        raw = database.read_bytes()
        manifest.update(database_bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
        self.archive.write_bytes(gzip.compress(encode(manifest).encode() + b"\n" + raw))

    def test_export_omits_invalidated_content_from_precisely_linked_rows(self):
        r, project, wrong = self.runtime, self.project, "invalidated-zephyr-claim-v71"
        with r.transaction():
            source, _ = r._event(project, "sample", "Stop", {"last_assistant_message": (wrong + " ") * 100},
                                 outcome="reported")
            r._work_capture_event(project, source["id"], self.workspace)
            healthy, _ = r._event(project, "sample", "PostToolUse", {"tool_name": "exec_command",
                "tool_response": {"exit_code": 1, "stderr": "genuine connection failure"}}, outcome="failed")
            r._work_capture_event(project, healthy["id"], self.workspace)
        case = r._problem(project, "sample", wrong, "operation", [source["id"], healthy["id"]])
        summary = r.record_work_summary(project, "invalid-zephyr-summary", {"title": wrong, "summary": wrong},
                                       [r.work_source_snapshot(project, source["id"])], "sample")

        def candidate(problem, event, title, content):
            return r.submit_candidate(project, problem_id=problem["id"], problem_revision=problem["revision"],
                title=title, content=content, category="operation", applicability="Fixture",
                limitations="Local record", validation_level="reported", evidence_refs=[event])["candidate_id"]

        origin = candidate(case, source["id"], "Port binding conclusion", wrong)
        review = prepare_review(r, project, [origin], "approve", wrong + " review note")
        formal = commit_review(r, project, review, "fixture-approve-origin")["results"][0]
        detail = self.event(project, "AssistantMessage", {"text": wrong})
        refs = [{"candidate_id": origin, "reference_version": references.assess(r, project, origin)["reference_version"]}]
        references.record_lineage(r, project, detail["id"], refs)
        child_case = r.feedback(project, "sample", wrong + " consequence", "operation",
                                event_refs=[detail["id"]], resolution=wrong)
        follow_up = next(item["id"] for item in r.review_packet(project, child_case["id"])["events"]
                         if item["type"] == "Feedback")
        r.db.execute("UPDATE events SET payload=json_remove(payload,'$.source_event_refs') WHERE id=?", (follow_up,))
        child = candidate(child_case, follow_up, "Port binding follow-up", wrong)
        derived = r.publish(project, child)
        independent = candidate(case, healthy["id"], "Connection failure note", "Independent HTTP failure evidence")
        kept = r.publish(project, independent)
        good_case = r._problem(project, "sample", "Independent connection failure", "operation", [healthy["id"]])
        with r.transaction():
            r.db.execute("INSERT INTO history_materials VALUES(?,?,?,?,?,0)",
                         ("fixture-material", project, "old-doc", "fixture-hash", encode({"content": wrong})))
            r.db.executemany("INSERT INTO history_units VALUES(?,?,?,?,?,?)", (
                ("bad-unit", project, "fixture-material", 0, encode({"summary": wrong}), case["id"]),
                ("good-unit", project, "fixture-material", 1, encode({"parts": 1}), good_case["id"]),
            ))

        r.invalidate_event(project, source["id"], "wrong workspace observation")
        changes = r.db.total_changes
        self.export()
        self.assertEqual(r.db.total_changes, changes)
        self.assertEqual(verify_project_archive(self.archive, require_private_projection=True)["status"], "verified")
        restored = self.root / "redacted-evidence.sqlite3"
        restore_project_archive(self.archive, restored)
        self.assertNotIn(wrong.encode(), restored.read_bytes())
        self.assertEqual(r.db.execute("SELECT summary FROM problems WHERE id=?", (case["id"],)).fetchone()[0], wrong)
        with closing(sqlite3.connect(restored)) as db:
            self.assertEqual(db.execute("SELECT payload,outcome FROM archive_events WHERE id=?",
                                       (source["id"],)).fetchone(), ("{}", "invalidated"))
            self.assertEqual(db.execute("SELECT payload,outcome FROM archive_events WHERE id=?",
                                       (detail["id"],)).fetchone(), ('{"source_invalidated":true}', "unknown"))
            self.assertEqual(db.execute("SELECT payload FROM archive_events WHERE id=?", (follow_up,)).fetchone()[0],
                             '{"source_invalidated":true}')
            self.assertEqual(db.execute("SELECT body FROM archive_work_memories WHERE id=?", (summary["id"],)).fetchone(),
                             ('{"source_invalidated":true}',))
            self.assertEqual(json.loads(db.execute("SELECT payload FROM archive_events WHERE type='CandidateReview'").fetchone()[0]),
                             {"candidate_refs": [origin], "source_invalidated": True})
            self.assertEqual(dict(db.execute("SELECT id,body FROM archive_history_units")),
                             {"bad-unit": '{"source_invalidated":true}', "good-unit": '{"parts":1}'})
            for result, event_id in ((formal, source["id"]), (derived, follow_up)):
                raw = db.execute("SELECT body FROM archive_knowledge WHERE id=?", (result["knowledge_id"],)).fetchone()[0]
                marker = json.loads(raw)
                self.assertTrue(marker["source_invalidated"])
                self.assertEqual(marker["evidence_refs"], [event_id])
            stored = db.execute("SELECT body FROM archive_knowledge WHERE id=?", (kept["knowledge_id"],)).fetchone()[0]
            self.assertEqual(json.loads(stored)["content"], "Independent HTTP failure evidence")
            self.assertEqual(db.execute("SELECT outcome FROM archive_events WHERE id=?", (healthy["id"],)).fetchone(), ("failed",))

        manifest_raw, database = gzip.decompress(self.archive.read_bytes()).split(b"\n", 1)
        manifest = json.loads(manifest_raw)
        for table, column, identity, fake in (("events", "payload", source["id"], encode({"text": wrong})),
                ("work_memories", "body", summary["id"], encode({"summary": wrong})),
                ("problems", "summary", case["id"], wrong),
                ("knowledge", "body", derived["knowledge_id"], encode({"content": wrong, "evidence_refs": [follow_up]}))):
            with self.subTest(table=table):
                modified = self.root / f"old-{table}.sqlite3"
                modified.write_bytes(database)
                with closing(sqlite3.connect(modified)) as db, db:
                    db.execute(f"UPDATE archive_{table} SET {column}=? WHERE id=?", (fake, identity))
                self.replace_archive_db(manifest, modified)
                self.assertEqual(verify_project_archive(self.archive)["status"], "verified")
                with self.assertRaisesRegex(ContractError, "invalidated evidence"):
                    verify_project_archive(self.archive, require_private_projection=True)

    def test_shared_archive_masks_legacy_feedback_and_keeps_independent_statement(self):
        r, project, wrong = self.runtime, self.project, "stale-feedback-archive-sentinel"
        source = self.event(project, "PostToolUse", {"text": wrong})
        case = r.feedback(project, "sample", "Project storage notes", category="project", event_refs=[source["id"]],
                          resolution=wrong)
        stale = next(item["id"] for item in r.review_packet(project, case["id"])["events"]
                     if item["type"] == "Feedback")
        r.feedback(project, "sample", case["summary"], category="project", resolution="independent reference survives")
        r.db.execute("UPDATE events SET payload=json_remove(payload,'$.source_event_refs') WHERE id=?", (stale,))
        r.db.execute("UPDATE events SET outcome='invalidated' WHERE id=?", (source["id"],))
        self.export()
        self.assertEqual(verify_project_archive(self.archive, require_private_projection=True)["status"], "verified")
        manifest_raw, database = gzip.decompress(self.archive.read_bytes()).split(b"\n", 1)
        self.assertNotIn(wrong.encode(), database)
        restored = self.root / "feedback-projection.sqlite3"
        restored.write_bytes(database)
        with closing(sqlite3.connect(restored)) as db, db:
            payload = db.execute("SELECT payload FROM archive_events WHERE id=?", (stale,)).fetchone()[0]
            self.assertEqual(json.loads(payload), {"source_invalidated": True})
            self.assertTrue(db.execute("SELECT 1 FROM archive_events WHERE type='Feedback' AND "
                                      "json_extract(payload,'$.resolution')='independent reference survives'").fetchone())
            db.execute("UPDATE archive_events SET payload=? WHERE id=?", (encode({"resolution": wrong}), stale))
        self.replace_archive_db(json.loads(manifest_raw), restored)
        with self.assertRaisesRegex(ContractError, "invalidated evidence"):
            verify_project_archive(self.archive, require_private_projection=True)

    def test_dense_legacy_feedback_uses_bounded_projection_in_both_archive_paths(self):
        r, project, size = self.runtime, self.project, 320
        earlier = self.event(project, "Feedback", {"resolution": "before the retracted evidence"})
        source = self.event(project, "PostToolUse", {"text": "retracted archive fixture"})
        case = r._problem(project, "sample", "Synthetic archive case", "operation", [source["id"]])["id"]
        independent = self.event(project, "Feedback", {"source_event_refs": [], "resolution": "independent"})
        evidence_ids = [digest(["archive-source", n]) for n in range(size)]
        legacy_ids = [digest(["archive-legacy", n]) for n in range(size)]
        with r.transaction():
            insert = "INSERT INTO events(id,project,conversation,type,outcome,payload,created) VALUES(?,?,?,?,?,?,?)"
            r.db.executemany(insert, ((event, project, "sample", "PostToolUse", "failed", '{}', n)
                                      for n, event in enumerate(evidence_ids)))
            r.db.executemany(insert, ((event, project, "sample", "Feedback", "reported",
                                       '{"resolution":"derived obsolete note"}', n)
                                      for n, event in enumerate(legacy_ids, size)))
            r.db.executemany("INSERT INTO problem_events(problem,event,role) VALUES(?,?,?)",
                             [(case, event, "attempt") for event in evidence_ids] +
                             [(case, event, "feedback") for event in (*legacy_ids, earlier["id"], independent["id"])])
            # On an older deployment the correction may have revised the root
            # without marking every dependent Feedback row physically.
            r.db.execute("UPDATE events SET outcome='invalidated' WHERE id=?", (source["id"],))

        paths = []

        def bounded_projection(db, identity, *, archive=False):
            calls = 0

            def check():
                nonlocal calls
                calls += 1
                return calls > 300  # Check query work rather than machine time.

            db.set_progress_handler(check, 1000)
            try:
                result = affected_archive_rows(db, identity, archive=archive)
            finally:
                db.set_progress_handler(None, 0)
            self.assertEqual(result["events"], {source["id"], *legacy_ids})
            paths.append(archive)
            return result

        with patch("agent_learning.storage_project_archive.affected_archive_rows", side_effect=bounded_projection):
            self.export()
            self.assertEqual(verify_project_archive(self.archive, require_private_projection=True)["status"], "verified")
        self.assertEqual(paths, [False, True])

    def test_reference_feedback_keeps_exact_versions_states_and_same_project_case_links(self):
        local = self.reported_counterexample(self.project, "unresolved")
        resolved = self.reported_counterexample(self.project, "resolved")
        foreign = self.reported_counterexample(self.other_project, "foreign")
        feedback_state = references.feedback_state(self.runtime, self.project, resolved["candidate_id"])
        references.resolve_feedback(self.runtime, self.project, resolved["candidate_id"], feedback_state["version"],
                                    "Rechecked the separate fixture evidence")
        # Corrupt bridge rows may point to a real candidate or case in another project.
        self.runtime.db.executemany("INSERT INTO candidate_reference_feedback VALUES(?,?,?,?,?,?,?)", (
            (self.project, local["candidate_id"], local["reference_version"], foreign["problem_id"],
             "unresolved", "foreign case", 0),
            (self.project, foreign["candidate_id"], foreign["reference_version"], local["problem_id"],
             "unresolved", "foreign candidate", 0),
        ))
        before = self.runtime.db.total_changes
        exported = self.export()
        self.assertEqual(exported["counts"]["candidate_reference_feedback"], 2)
        database = self.root / "candidate-evidence.sqlite3"
        restore_project_archive(self.archive, database)
        with closing(sqlite3.connect(database)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT f.candidate_id,f.reference_version,f.problem_id,f.state,c.status "
                "FROM archive_candidate_reference_feedback f JOIN archive_candidates c "
                "ON c.project=f.project AND c.id=f.candidate_id JOIN archive_problems p "
                "ON p.project=f.project AND p.id=f.problem_id ORDER BY f.state").fetchall(), [
                    (item["candidate_id"], item["reference_version"], item["problem_id"], state, "candidate")
                    for item, state in ((resolved, "resolved"), (local, "unresolved"))
                ])
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_schema WHERE name='archive_candidate_reference_receipts'").fetchone())
        header, _ = gzip.decompress(self.archive.read_bytes()).split(b"\n", 1)
        manifest = json.loads(header)
        verified = database.read_bytes()
        invalid_fields = (
            ("problem_id", "missing-case"), ("state", "unknown"), ("state", None),
            ("reference_version", "x" * 64), ("reference_version", "a" * 64 + "\x00suffix"),
            ("reference_version", "a" * 62 + "\x00b"),
            ("created", None), ("created", "not a timestamp"), ("created", float("inf")),
            ("created", -1), ("created", 10 ** 12 + 1),
        )
        for column, value in invalid_fields:
            with self.subTest(column=column):
                database.write_bytes(verified)
                with closing(sqlite3.connect(database)) as db, db:
                    db.execute(f"UPDATE archive_candidate_reference_feedback SET {column}=? WHERE state='unresolved'", (value,))
                self.replace_archive_db(manifest, database)
                with self.assertRaisesRegex(ContractError, "invalid candidate feedback"):
                    verify_project_archive(self.archive)
        database.write_bytes(verified)
        with closing(sqlite3.connect(database)) as db, db:
            db.execute("UPDATE archive_candidate_reference_feedback SET summary=? WHERE state='unresolved'",
                       (encode({"context_handle": "c" * 32}),))
        self.replace_archive_db(manifest, database)
        self.assertEqual(verify_project_archive(self.archive)["status"], "verified")
        with self.assertRaisesRegex(ContractError, "exposed context handle"):
            verify_project_archive(self.archive, require_private_projection=True)
        self.assertEqual(self.runtime.db.total_changes, before)

    def test_distinct_cases_at_one_version_verify_but_duplicate_feedback_keys_fail(self):
        local = self.reported_counterexample(self.project, "shared-version")
        independent = self.runtime.feedback(self.project, "another-reader", "Independent repeat of the concern")
        self.runtime.db.execute("INSERT INTO candidate_reference_feedback VALUES(?,?,?,?,?,?,?)", (
            self.project, local["candidate_id"], local["reference_version"], independent["id"],
            "unresolved", "Independent same-version case", 1,
        ))
        exported = self.export()
        self.assertEqual(exported["counts"]["candidate_reference_feedback"], 2)
        self.assertEqual(verify_project_archive(self.archive)["status"], "verified")
        database = self.root / "same-version-evidence.sqlite3"
        restore_project_archive(self.archive, database)
        verified = database.read_bytes()
        header, _ = gzip.decompress(self.archive.read_bytes()).split(b"\n", 1)
        with closing(sqlite3.connect(database)) as db:
            self.assertCountEqual(db.execute("SELECT problem_id FROM archive_candidate_reference_feedback").fetchall(),
                                  [(local["problem_id"],), (independent["id"],)])

        for state in ("unresolved", "resolved"):
            with self.subTest(state=state):
                database.write_bytes(verified)
                manifest = json.loads(header)
                manifest["metadata"]["counts"]["candidate_reference_feedback"] = 3
                table = "archive_candidate_reference_feedback"
                with closing(sqlite3.connect(database)) as db, db:
                    db.execute(f"INSERT INTO {table} (redacted,project,candidate_id,reference_version,problem_id,state,"
                               f"summary,created) SELECT redacted,project,candidate_id,reference_version,problem_id,?,"
                               f"summary,created FROM {table} WHERE problem_id=?", (state, local["problem_id"]))
                    manifest["metadata"]["redacted_rows"] += db.execute(
                        f"SELECT redacted FROM {table} ORDER BY archive_sequence DESC LIMIT 1").fetchone()[0]
                    db.execute("UPDATE archive_manifest SET metadata=?", (encode(manifest["metadata"]),))
                self.replace_archive_db(manifest, database)
                with self.assertRaisesRegex(ContractError, "duplicate candidate feedback keys"):
                    verify_project_archive(self.archive)
                target = self.root / f"duplicate-{state}.sqlite3"
                with self.assertRaisesRegex(ContractError, "duplicate candidate feedback keys"):
                    restore_project_archive(self.archive, target)
                self.assertFalse(target.exists())

    def test_previous_archive_format_remains_readable_and_rejects_format_schema_mismatch(self):
        self.export()
        header, raw = gzip.decompress(self.archive.read_bytes()).split(b"\n", 1)
        manifest = json.loads(header)
        database = self.root / "previous-format.sqlite3"
        database.write_bytes(raw)
        manifest["metadata"]["format"] = "agent-learning-project-archive-v1"
        del manifest["metadata"]["counts"]["candidate_reference_feedback"]
        with closing(sqlite3.connect(database)) as db, db:
            db.execute("DROP TABLE archive_candidate_reference_feedback")
            db.execute("PRAGMA user_version=1")
            db.execute("UPDATE archive_manifest SET metadata=?", (encode(manifest["metadata"]),))
        self.replace_archive_db(manifest, database)
        self.assertEqual(verify_project_archive(self.archive, require_private_projection=True)["format"],
                         "agent-learning-project-archive-v1")
        output = self.root / "recovered-v1.sqlite3"
        self.assertEqual(restore_project_archive(self.archive, output)["status"], "restored")
        with closing(sqlite3.connect(database)) as db:
            db.execute("PRAGMA user_version=2")
        self.replace_archive_db(manifest, database)
        with self.assertRaisesRegex(ContractError, "SQLite structure"):
            verify_project_archive(self.archive)
        manifest["metadata"]["format"] = ["invalid"]
        self.replace_archive_db(manifest, database)
        with self.assertRaisesRegex(ContractError, "invalid manifest"):
            verify_project_archive(self.archive)

    def test_round_trip_preserves_provenance_and_excludes_other_projects_and_authority(self):
        runtime_db = self.runtime.db
        handle = self.runtime.register_context(self.project, "sample")["context_handle"]
        with self.runtime.transaction():
            initial = self.event(self.project, "PreToolUse", {
                "tool_input": {"context_handle": handle, "modelSettings": {"base_url": "private-model-endpoint"}},
                "comment": f"binding context_handle={handle}",
            })
            foreign = self.event(self.other_project, "PostToolUse", {"foreign": "unrelated evidence"})
            task = self.event(self.project, "TaskUpdate", {
                "goal": "Public goal", "status": "active", "write_version": 1, "scope": {"opaque": "private-task"},
            })
            approval = self.event(self.project, "ExecutionApproval", {
                "rules": {"allowed_paths": ["private-policy"]}, "write_version": 2, "execution_epoch": 9,
            })
            tool = self.event(self.project, "PostToolUse", {
                "tool_name": "mcp__agent_learning__task_update",
                "tool_input": {"scope": {"opaque": "private-tool-scope"}},
                "tool_response": {"isError": False, "content": ['{"scope":{"opaque":"private-mcp-output"}}']},
            })
            runtime_db.execute("INSERT INTO problems(id,project,conversation,revision,summary,category,status,created) "
                               "VALUES(?,?,?,?,?,?,?,?)", ("problem", self.project, "sample", 1, "summary", "case", "open", 1))
            for event in (initial, foreign):
                runtime_db.execute("INSERT INTO problem_events(problem,event,role) VALUES(?,?,?)",
                                   ("problem", event["id"], "evidence"))
            runtime_db.execute("INSERT INTO knowledge VALUES(?,?,?,?,?)",
                               (self.project, "knowledge", 1, '{"title":"Public reference"}', 1))
            watermark = runtime_db.execute("SELECT rowid FROM events WHERE id=?", (task["id"],)).fetchone()[0]
            runtime_db.execute("INSERT INTO knowledge_actions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                self.project, "request", "input-digest", "{}", "revoke", "knowledge", 1, "owner", "reason", "[]",
                encode({"event_watermark": watermark}), "{}", "{}", 2,
            ))

        source_events = [tuple(row) for row in runtime_db.execute(
            "SELECT rowid,id,capture_digest,business_digest FROM events WHERE project=? ORDER BY rowid", (self.project,)
        )]
        before = runtime_db.total_changes
        exported = self.export()
        verified = verify_project_archive(self.archive)
        destination = self.root / "evidence.sqlite3"
        restored = restore_project_archive(self.archive, destination)
        self.assertEqual(FORMAT, exported["format"])
        self.assertEqual(self.project, exported["project_id"])
        self.assertEqual(["exported", "verified", "restored"], [item["status"] for item in (exported, verified, restored)])
        self.assertEqual({exported["archive_id"]}, {item["archive_id"] for item in (verified, restored)})
        self.assertTrue(restored["read_only_evidence"])
        self.assertEqual(exported["sha256"], hashlib.sha256(destination.read_bytes()).hexdigest())
        self.assertEqual(1, exported["counts"]["problem_events"])
        self.assertEqual(4, exported["redacted_rows"])

        with closing(sqlite3.connect(destination.as_uri() + "?mode=ro", uri=True)) as db:
            self.assertEqual(source_events, db.execute(
                "SELECT archive_sequence,id,capture_digest,business_digest FROM archive_events ORDER BY archive_sequence"
            ).fetchall())
            rows = dict(db.execute("SELECT id,payload FROM archive_events"))
            self.assertEqual({"goal": "Public goal", "status": "active", "write_version": 1}, json.loads(rows[task["id"]]))
            self.assertEqual({"write_version": 2, "execution_epoch": 9}, json.loads(rows[approval["id"]]))
            self.assertEqual({"tool_name": "mcp__agent_learning__task_update", "tool_response": {"isError": False}},
                             json.loads(rows[tool["id"]]))
            self.assertEqual([(initial["id"],)], db.execute("SELECT event FROM archive_problem_events").fetchall())
            self.assertEqual([(encode({"event_watermark": watermark}),)], db.execute(
                "SELECT before_state FROM archive_knowledge_actions").fetchall())
            self.assertTrue(all(name.startswith("archive_") for name, in db.execute("SELECT name FROM sqlite_schema")))
        for secret in (handle, "private-task", "private-policy", "private-model-endpoint", "unrelated evidence",
                       "private-tool-scope", "private-mcp-output"):
            self.assertNotIn(secret.encode(), destination.read_bytes())
        self.assertEqual(before, runtime_db.total_changes)

    def test_native_private_calls_keep_receipts_and_ordinary_native_evidence(self):
        cases = [
            ("PreToolUse", "mcp__agent-learning_agent_learning__task_update",
             {"scope": {"opaque": "private-native-scope"}}, ""),
            ("PreToolUse", "agent-learning_agent_learning_task_update",
             {"scope": {"opaque": "private-native-registry-id"}}, ""),
            ("PostToolUse", "call_mcp_tool", {"serverName": "agent-learning_agent_learning", "toolName": "learning_panel_direct_action",
                                             "arguments": {"opaque": "private-native-panel"}}, "private-native-error"),
            ("PostToolUse", "call_mcp_tool", {"serverName": "ordinary", "toolName": "task_update",
                                             "arguments": {"summary": "ordinary evidence"}}, "ordinary error"),
        ]
        with closing(Runtime(self.home, config={}, host="antigravity")) as runtime:
            adapter = AntigravityAdapter(runtime, self.workspace, "enforce")
            for step, (kind, tool, args, error) in enumerate(cases):
                raw = {"conversationId": "native-chat", "workspacePaths": [str(self.workspace), str(self.other)],
                       "stepIdx": step, "toolCall": {"name": tool, "args": args}, "error": error}
                adapter.handle(kind, raw)
            source = [tuple(row) for row in runtime.db.execute(
                "SELECT rowid,id,capture_digest,business_digest FROM events "
                "WHERE project=? AND type LIKE 'Antigravity%ToolUse' ORDER BY rowid", (self.project,))]
            self.assertEqual(len(cases), len(source))

        export_project_archive(self.home, self.workspace, self.archive, host="antigravity")
        verified = verify_project_archive(self.archive, require_private_projection=True)
        self.assertEqual(3, verified["redacted_rows"])
        destination = self.root / "native-evidence.sqlite3"
        restore_project_archive(self.archive, destination)
        with closing(sqlite3.connect(destination.as_uri() + "?mode=ro", uri=True)) as db:
            restored = db.execute("SELECT archive_sequence,id,capture_digest,business_digest,redacted,payload FROM archive_events "
                                  "WHERE type LIKE 'Antigravity%ToolUse' ORDER BY archive_sequence").fetchall()
        self.assertEqual(source, [row[:4] for row in restored])
        self.assertEqual([1, 1, 1, 0], [row[4] for row in restored])
        direct, registry, wrapped, ordinary = [json.loads(row[5]) for row in restored]
        self.assertEqual("workspace_association_unknown", direct["reason"])
        self.assertEqual({"name": "mcp__agent-learning_agent_learning__task_update"}, direct["toolCall"])
        self.assertEqual({"name": "agent-learning_agent_learning_task_update"}, registry["toolCall"])
        self.assertEqual({"name": "call_mcp_tool"}, wrapped["toolCall"])
        self.assertIs(wrapped["isError"], True)
        self.assertEqual("ordinary evidence", ordinary["toolCall"]["args"]["arguments"]["summary"])
        self.assertEqual("ordinary error", ordinary["error"])
        for secret in (b"private-native-scope", b"private-native-registry-id", b"private-native-panel", b"private-native-error"):
            self.assertNotIn(secret, destination.read_bytes())

    def test_normalized_wrappers_require_recognizable_private_tool_identity(self):
        with self.runtime.transaction():
            wrapped = self.event(self.project, "PostToolUse", {
                "tool_name": "mcpServer/tool/call", "tool_input": {"server": "agent_learning", "tool": "session_context",
                    "arguments": {"opaque": "private input"}},
                "tool_response": {"isError": False, "text": "private response"},
            })
            legacy = self.event(self.project, "PreToolUse", {"tool_name": "legacy_host_wrapper_task_update",
                                                            "tool_input": {"opaque": "private legacy input"}})
            for name, args in (("outside_tool", {"opaque": "public evidence"}),
                               ("call_mcp_tool", {"tool": "task_update", "arguments": {"opaque": "unknown server"}})):
                self.event(self.project, "PreToolUse", {"tool_name": name, "tool_input": args})
        self.export()
        policy = verify_project_archive(self.archive, require_private_projection=True)
        self.assertEqual(2, policy["redacted_rows"])
        destination = self.root / "normalized-evidence.sqlite3"
        restore_project_archive(self.archive, destination)
        with closing(sqlite3.connect(destination.as_uri() + "?mode=ro", uri=True)) as db:
            evidence = dict(db.execute("SELECT id,payload FROM archive_events"))
        self.assertEqual({"tool_name": "mcpServer/tool/call", "tool_response": {"isError": False}}, json.loads(evidence[wrapped["id"]]))
        self.assertEqual({"tool_name": "legacy_host_wrapper_task_update"}, json.loads(evidence[legacy["id"]]))
        self.assertTrue(any("public evidence" in payload for payload in evidence.values()))
        self.assertTrue(any("unknown server" in payload for payload in evidence.values()))

    def test_compacted_independent_inputs_are_restored_before_archive_projection(self):
        runtime = self.runtime
        args = {"path": "public path " * 20, SOURCE_FIELD: "ordinary nested value"}
        private_args = {"server": "agent_learning", "tool": "session_context",
                        "arguments": {"opaque": "private normalized scope " * 12}}
        calls = []
        with runtime.transaction():
            for operation, tool, inputs, output in (
                    ("public-operation", "read", args, "visible result"),
                    ("private-operation", "mcpServer/tool/call", private_args, "private normalized result")):
                base = {"tool_name": tool, "tool_input": inputs, "host_epoch": 4}
                pre, _ = runtime._event(self.project, "sample", "PreToolUse",
                    {**base, "control_decision": {"decision": "observed"}}, operation_id=operation)
                post, _ = runtime._event(self.project, "sample", "PostToolUse",
                    {**base, "tool_response": {"isError": False, "text": output}},
                    operation_id=operation, outcome="call_completed", _input_source=pre["id"])
                self.assertEqual(pre["id"], json.loads(post["payload"])[SOURCE_FIELD])
                self.assertNotIn("tool_input", json.loads(post["payload"]))
                calls.append((pre["id"], post["id"], post["capture_digest"]))
        _, public_post, public_digest = calls[0]
        _, private_post, private_digest = calls[1]
        self.export()
        self.assertEqual("verified", verify_project_archive(self.archive, require_private_projection=True)["status"])
        destination = self.root / "compacted-evidence.sqlite3"
        restore_project_archive(self.archive, destination)
        with closing(sqlite3.connect(destination.as_uri() + "?mode=ro", uri=True)) as db:
            evidence = {identity: (digest, redacted, json.loads(body)) for identity, digest, redacted, body
                        in db.execute("SELECT id,capture_digest,redacted,payload FROM archive_events")}
        self.assertEqual((public_digest, 0, {"tool_name": "read", "tool_input": args,
                         "host_epoch": 4, "tool_response": {"isError": False, "text": "visible result"}}),
                         evidence[public_post])
        self.assertEqual((private_digest, 1, {"tool_name": "mcpServer/tool/call", "host_epoch": 4,
                                              "tool_response": {"isError": False}}), evidence[private_post])

    def test_export_rejects_broken_reference_but_preserves_a_correction_tombstone(self):
        event = self.event(self.project, "PostToolUse", {"tool_name": "read", "tool_input": {"path": "public"}})
        self.runtime.db.execute("UPDATE events SET payload=? WHERE id=?",
                                (encode({"tool_name": "read", SOURCE_FIELD: "missing input"}), event["id"]))
        with self.assertRaisesRegex(ContractError, "tool input reference could not be verified"):
            self.export()
        self.assertFalse(self.archive.exists())
        self.runtime.invalidate_event(self.project, event["id"], "Fixture observation was invalid")
        self.export()
        self.assertEqual("verified", verify_project_archive(self.archive, require_private_projection=True)["status"])
        destination = self.root / "invalidated-evidence.sqlite3"
        restore_project_archive(self.archive, destination)
        with closing(sqlite3.connect(destination.as_uri() + "?mode=ro", uri=True)) as db:
            self.assertEqual(("invalidated", "{}"), db.execute(
                "SELECT outcome,payload FROM archive_events WHERE id=?", (event["id"],)).fetchone())

    def test_strict_verification_rejects_an_unresolved_storage_marker(self):
        event = self.event(self.project, "PostToolUse", {"tool_name": "read", "tool_input": {"path": "public"}})
        self.export()
        destination = self.root / "incomplete-evidence.sqlite3"
        restore_project_archive(self.archive, destination)
        header, _ = gzip.decompress(self.archive.read_bytes()).split(b"\n", maxsplit=1)
        with closing(sqlite3.connect(destination)) as db, db:
            db.execute("UPDATE archive_events SET payload=? WHERE id=?",
                       (encode({"tool_name": "read", SOURCE_FIELD: "missing input"}), event["id"]))
        self.replace_archive_db(json.loads(header), destination)
        with self.assertRaisesRegex(ContractError, "unresolved tool input reference"):
            verify_project_archive(self.archive, require_private_projection=True)

    def test_current_reader_accepts_archive_from_schema_26(self):
        self.runtime.db.execute("PRAGMA user_version=26")
        self.export()
        verified = verify_project_archive(self.archive, require_private_projection=True)
        self.assertEqual(26, verified["source_schema"])

    def test_strict_verification_rejects_legacy_unprojected_private_events(self):
        with self.runtime.transaction():
            self.event(self.project, "AntigravityPreToolUse", {"toolCall": {"name": "mcp__agent_learning__task_update",
                                                                            "args": {"scope": {"opaque": "legacy scope"}}}})
        self.export()
        destination = self.root / "legacy.sqlite3"
        restore_project_archive(self.archive, destination)
        header, _ = gzip.decompress(self.archive.read_bytes()).split(b"\n", maxsplit=1)
        manifest = json.loads(header)
        manifest["metadata"]["redacted_rows"] = 0
        with closing(sqlite3.connect(destination)) as db, db:
            db.execute("UPDATE archive_manifest SET metadata=?", (encode(manifest["metadata"]),))
            db.execute("UPDATE archive_events SET payload=?, redacted=0 WHERE type='AntigravityPreToolUse'", (
                encode({"toolCall": {"name": "mcp__agent_learning__task_update", "args": {"scope": {"opaque": "legacy scope"}}}}),
            ))
        records = destination.read_bytes()
        manifest.update(database_bytes=len(records), sha256=hashlib.sha256(records).hexdigest())
        self.archive.write_bytes(gzip.compress(encode(manifest).encode() + b"\n" + records))
        self.assertEqual("verified", verify_project_archive(self.archive)["status"])
        self.assertEqual("restored", restore_project_archive(self.archive, self.root / "legacy-recovered.sqlite3")["status"])
        with self.assertRaisesRegex(ContractError, "export it again before sharing"):
            verify_project_archive(self.archive, require_private_projection=True)

    def test_restore_rejects_existing_sqlite_companions(self):
        self.export()
        destination = self.root / "evidence.sqlite3"
        for suffix in ("-wal", "-shm", "-journal"):
            with self.subTest(suffix=suffix):
                companion = destination.with_name(destination.name + suffix)
                companion.write_bytes(b"keep user data")
                with self.assertRaises(ContractError):
                    restore_project_archive(self.archive, destination)
                self.assertEqual(b"keep user data", companion.read_bytes())
                self.assertFalse(destination.exists())
                companion.unlink()

    def test_rejects_corruption_and_does_not_publish_partial_restore(self):
        self.export()
        valid = self.archive.read_bytes()
        destination = self.root / "evidence.sqlite3"
        for corrupted in (valid[:-1], b"not gzip", valid[:-8] + b"0" * 8):
            with self.subTest(corrupted=corrupted[-8:]):
                self.archive.write_bytes(corrupted)
                with self.assertRaises(ContractError):
                    verify_project_archive(self.archive)
                with self.assertRaises(ContractError):
                    restore_project_archive(self.archive, destination)
                self.assertFalse(destination.exists())

    def test_valid_checksum_does_not_allow_a_modified_database_schema(self):
        self.export()
        header, records = gzip.decompress(self.archive.read_bytes()).split(b"\n", maxsplit=1)
        altered = self.root / "altered.sqlite3"
        altered.write_bytes(records)
        with closing(sqlite3.connect(altered)) as db:
            db.execute("CREATE TABLE private_settings(secret TEXT)")
        records = altered.read_bytes()
        manifest = json.loads(header)
        manifest.update(database_bytes=len(records), sha256=hashlib.sha256(records).hexdigest())
        self.archive.write_bytes(gzip.compress(encode(manifest).encode() + b"\n" + records))
        with self.assertRaisesRegex(ContractError, "SQLite structure"):
            verify_project_archive(self.archive)

    def test_rejects_unknown_workspace_missing_runtime_and_existing_destinations(self):
        unknown = self.root / "unknown"
        unknown.mkdir()
        with self.assertRaises(ContractError):
            export_project_archive(self.home, unknown, self.archive)
        missing_home = self.root / "missing"
        with self.assertRaises(ContractError):
            export_project_archive(missing_home, self.workspace, self.archive)
        self.assertFalse(missing_home.exists())
        self.assertFalse(self.archive.exists())
        self.export()
        original = self.archive.read_bytes()
        with self.assertRaises(ContractError):
            self.export()
        with self.assertRaises(ContractError):
            restore_project_archive(self.archive, self.archive)
        with self.assertRaises(ContractError):
            restore_project_archive(self.archive, self.root / "runtime.sqlite3")
        self.assertEqual(original, self.archive.read_bytes())


if __name__ == "__main__":
    unittest.main()
