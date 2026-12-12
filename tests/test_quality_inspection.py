"""CLI integration and bounded all-project snapshots with no live runtime."""
import contextlib
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from agent_learning.cli import main
from agent_learning.phase_review import configure
from agent_learning.quality_inspection import inspect_quality
from agent_learning.runtime import Runtime, ContractError


class QualityInspectionTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.home = Path(root.name) / "home"
        self.workspace = Path(root.name) / "private-path"
        self.workspace.mkdir()
        self.r = Runtime(self.home, config={})
        self.addCleanup(self.r.close)
        self.p = self.r.project(self.workspace)
        self.r.db.execute("INSERT INTO projects(id) VALUES('zzz')")

    def test_existing_snapshot_is_required_and_scope_must_be_explicit(self):
        fresh = self.home / "absent"
        with self.assertRaises(ContractError):
            inspect_quality(fresh, all_projects=True)
        self.assertFalse(fresh.exists())
        with self.assertRaises(ContractError):
            inspect_quality(self.home)
        with self.assertRaises(ContractError):
            inspect_quality(self.home, self.workspace, all_projects=True)
        with self.assertRaises(ContractError):
            inspect_quality(self.home, self.home)
        with self.assertRaises(ContractError):
            inspect_quality(self.home, self.workspace, examples=101)

    def test_report_separates_prior_accounts_from_current_stages_and_omits_content(self):
        configure(self.r, self.p, {"mode": "phase"}, 0)
        for chat in ("prior", "live"):
            self.r.task_update(self.p, chat, "Private goal", new_task=True)
            self.r.task_update(self.p, chat, "Private goal", status="delivered")
        self.r.db.execute("UPDATE review_phases SET governance_epoch=governance_epoch+1 WHERE conversation='prior'")
        out = io.StringIO()
        with patch.object(Runtime, "__init__", side_effect=AssertionError("must not open runtime")), \
                contextlib.redirect_stdout(out):
            self.assertEqual(main(["--workspace", str(self.workspace), "--home", str(self.home),
                                   "quality-report", "--deep-work", "--examples", "50"]), 0)
        result = json.loads(out.getvalue())
        self.assertTrue(result["deep_work"])
        self.assertEqual(result["projects"][0]["work"]["limit"], 20000)
        self.assertNotIn("Private goal", out.getvalue())
        self.assertNotIn("private-path", out.getvalue())
        self.assertEqual(result["database_changes"], 0)
        self.assertEqual(len(result["projects"]), 1)
        self.assertEqual(result["page_summary"]["awaiting_stop"],
                         {"historical": 1, "current": 1, "unknown": 0})
        self.assertEqual(result["projects"][0]["awaiting_stop"],
                         [{"host_scope": "codex:default", "current": 1, "historical": 1, "unknown": 0}])
        self.assertEqual(result["projects"][0]["events"]["status"], "ok")

    def test_summary_counts_projects_separately_even_without_examples(self):
        for project in (self.p, "zzz"):
            self.r.db.execute("INSERT INTO knowledge VALUES(?, 'same-id', 1, '{}', 1)", (project,))
            self.r.db.execute("INSERT INTO active VALUES(?, 'same-id', 1)", (project,))
            cards = json.dumps([{"kind": kind, "item_id": "same", "digest": "same", "chars": chars}
                                for kind, chars in (("work_index", 40), ("file_update", 50))])
            for i in range(2):
                self.r.db.execute("INSERT INTO context_output_observations VALUES(?,?, 'c','','host',1,'s','task',"
                                  "1,'',1,'persistent',90,'raw',?,strftime('%s','now'))",
                                  (f"{project}-{i}", project, cards))
        report = inspect_quality(self.home, all_projects=True, examples=0)
        context = report["page_summary"]["context"]
        self.assertEqual(context["cards_by_kind"], {"work_index": 4, "file_update": 4})
        self.assertEqual(context["repeats_by_kind"], {"work_index": 2, "file_update": 2})
        self.assertEqual(context["repeat_chars_by_kind"], {"work_index": 80, "file_update": 100})
        self.assertEqual(context["file_update_repeats_by_state"], {"unknown": 2})
        self.assertEqual(context["file_update_repeat_chars_by_state"], {"unknown": 100})
        self.assertFalse(context["truncated"])
        self.assertEqual(report["page_summary"]["review_priority"],
                         {"checked": 2, "recommended": 2, "by_reason": {"source_risk": 2}, "truncated": False})
        for project in report["projects"]:
            self.assertEqual(project["review_priority"]["recommended"], 1)
            self.assertEqual(project["review_priority"]["examples"], [])
        self.assertEqual(report["database_changes"], 0)

    def test_interrupted_source_query_keeps_completed_sections_and_reports_partial(self):
        self.r.db.executemany("INSERT INTO work_memories VALUES(?,?,NULL,1,'{}','hash','ws','c',NULL,NULL,NULL,1)",
                             [(self.p, "first"), (self.p, "second")])
        from agent_learning.quality_report import _work
        def interrupted(*_):
            yield "first", True, {"source_links_missing"}
            raise sqlite3.OperationalError("interrupted")
        def timed(db, project, limit, deadline, example_limit):
            with patch("agent_learning.quality_report.time.monotonic", side_effect=[1, 1, 3]), \
                    patch("agent_learning.quality_report._work_findings", interrupted):
                return _work(db, project, limit, 3, example_limit)
        with patch("agent_learning.quality_report._work", timed):
            result = inspect_quality(self.home, self.workspace, deep_work=True)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["projects"][0]["reason"], "work_query_budget_exceeded")
        totals = result["page_summary"]
        self.assertEqual((totals["projects_partial"], totals["projects_unavailable"]), (1, 0))
        self.assertEqual(totals["formal"]["checked"], 0)
        self.assertEqual(totals["work"], {"checked": 1, "total": 2, "with_findings": 1})
        self.assertEqual(result["database_changes"], 0)

    def test_page_boundary_missing_coverage_and_one_interrupted_project(self):
        with patch("agent_learning.quality_inspection._PAGE", 1):
            page = inspect_quality(self.home, all_projects=True)
            self.assertEqual(page["next_after"], self.p)
            last = inspect_quality(self.home, all_projects=True, after=page["next_after"])
            self.assertIsNone(last["next_after"])
            self.assertEqual(last["projects"][0]["project_id"], "zzz")
        from agent_learning.quality_report import project_quality
        def fail_first(db, project, **kwargs):
            if project == self.p:
                raise sqlite3.OperationalError("interrupted")
            return project_quality(db, project, **kwargs)
        with patch("agent_learning.quality_report.project_quality", side_effect=fail_first):
            result = inspect_quality(self.home, all_projects=True)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["projects"][0]["reason"], "query_budget_exceeded")
        self.assertEqual(result["projects"][1]["status"], "ok")
        self.assertEqual(result["page_summary"]["projects_unavailable"], 1)
        self.assertTrue(result["page_summary"]["review_priority"]["truncated"])
        self.assertTrue(result["page_summary"]["context"]["truncated"])
        self.assertEqual(result["page_summary"]["projects_checked"], 1)
        self.assertEqual(result["database_changes"], 0)
