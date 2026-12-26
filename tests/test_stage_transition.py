"""Automatic transition from a delivered phase to one explicit research objective."""
import json
import sqlite3
import unittest
from unittest.mock import patch

from agent_learning.runtime import Runtime
from tests import test_task_focus as fixtures


class StageTransitionTests(unittest.TestCase):
    setUp = fixtures.TaskFocusTests.setUp
    runtime = fixtures.TaskFocusTests.runtime
    candidate = fixtures.TaskFocusTests.candidate
    fact = fixtures.TaskFocusTests.fact
    cards = staticmethod(fixtures.TaskFocusTests.cards)

    OBJECTIVE = "延续 K8 制造测试第六阶段，研究可复核的扭矩采样与方案选择。"
    GOAL = OBJECTIVE + "限定原隔离研究分支，不改主线、部署、K3 或用户原件。"
    PRIOR = "K8 制造测试第五阶段已完成。\n扭矩采样能够区分两套方案。原始读数保留在实验记录。"

    def record(self, text, *, session="reader", delivered=True, workspace=None, completion="complete"):
        c = self.r.host_conversation(session)
        t = self.r.task_update(self.p, c, "制造测试", new_task=True)
        if delivered:
            t = self.r.task_update(self.p, c, t["goal"], status="delivered",
                                   expected_task_id=t["id"], expected_write_version=t["write_version"])
        payload = {"last_assistant_message": text, "completion": completion}
        with self.r.transaction():
            event, _ = self.r._event(self.p, c, "Stop", payload, task_id=t["id"],
                                     task_revision=t["revision"], task_write_version=t["write_version"],
                                     outcome="reported")
            return self.r._work_capture_event(self.p, event["id"], workspace or self.workspace)["memory_id"]

    def begin(self, goal=None, session="reader"):
        c = self.r.host_conversation(session)
        self.r.task_update(self.p, c, goal or self.GOAL, new_task=True)
        return c

    def restore(self, c, **options):
        return self.r._context(self.p, c, workspace=self.workspace, compact=True, **options)

    def test_boundary_does_not_select_only_background_on_all_hosts(self):
        for host in ("codex", "dsh", "antigravity"):
            with self.subTest(host=host):
                if host != "codex":
                    self.r, self.p = self.runtime(host)
                old = self.record("K8 制造测试第二阶段结论。\n" + self.GOAL)
                prior = self.record(self.PRIOR)
                c = self.begin()
                output = (self.r._context(self.p, c, self.GOAL, workspace=self.workspace, delivery="ephemeral")
                          if host == "antigravity" else self.restore(c))
                self.assertIn(prior, output)
                if old in output:
                    self.assertLess(output.index(prior), output.index(old))
                card = json.loads(next(s.split("] ", 1)[1] for s in output.splitlines() if prior in s))
                self.assertTrue(card["read_required"])
                self.assertEqual(card["validation_level"], "reported")
                self.assertFalse(card.get("summary"))
                self.assertNotEqual(card.get("reference_role"), "task_handoff")
                self.assertLessEqual(len(output), self.r.config["injection_max_chars"])

    def test_main_fact_uses_spare_title_only_and_keeps_strict_guard(self):
        guard = self.fact("K8 与 K3 共用限制", "K8 制造测试与 K3 必须使用相同的扭矩采样时间。")
        primary = self.fact("K8 扭矩采样与方案选择", "制造测试中，K8 使用扭矩采样与方案选择。内部数值不得外推。")
        self.fact("K3 扭矩采样与方案选择", "K3 独立试验不适用于另一模块。")
        c = self.begin()
        before = self.r.search(self.p, self.GOAL, _automatic=True)["items"]
        output = self.restore(c)
        cards = self.cards(output)
        self.assertIn(guard, cards)
        self.assertEqual(set(cards), {primary, guard})
        self.assertEqual(cards[primary]["reference_role"], "task_focus")
        self.assertNotIn("内部数值", output)
        self.assertEqual(before, self.r.search(self.p, self.GOAL, _automatic=True)["items"])

    def test_no_broadening_when_the_second_module_is_part_of_the_subject(self):
        from agent_learning.knowledge_index import normalized_query_plan
        from agent_learning.task_focus import task_focus
        for goal in ("研究 K8 的扭矩采样与 K3 的差异，不改主线和 K3。",
                     "延续 K8 第六阶段，对比 K3 的扭矩采样。不改 K3。",
                     "研究 K8 第六阶段，复核扭矩采样。不改主线、K3，除非失败。",
                     "研究 K8 的扭矩采样。不改 K3 和 K3 的接口。",
                     "研究 K8 第六阶段与第五阶段的差别。不改 K3。",
                     "研究 K8 第六阶段，扭矩采样。不改 K3 或 K4。",
                     "研究 K8 第六阶段，扭矩采样。不改主线，改 K3。"):
            with self.subTest(goal=goal):
                self.assertIsNone(task_focus(goal, normalized_query_plan(goal)))

    def test_only_recent_matching_delivery_in_same_checkout_can_supply_a_missing_anchor(self):
        other = self.root / "other"
        other.mkdir()
        for i, (message, kwargs) in enumerate((
                (self.PRIOR, {"delivered": False}), (self.PRIOR, {"workspace": other}),
                (self.PRIOR, {"completion": "partial"}), (self.PRIOR, {"session": "sibling"}),
                (self.PRIOR.replace("第五", "第二"), {}), (self.PRIOR.replace("K8", "K3"), {}),
                ("K8 制造测试第五阶段已完成。\n校对了库存清单。", {}))):
            with self.subTest(i=i):
                session = f"c{i}"
                memory = self.record(message, **{"session": session, **kwargs})
                self.assertNotIn(memory, self.restore(self.begin(session=session)))

    def test_later_prompt_and_obsolete_delivery_are_not_overridden(self):
        prior = self.record(self.PRIOR)
        c = self.begin()
        self.assertNotIn(prior, self.r._context(self.p, c, "切换到库存清单", workspace=self.workspace))
        self.assertNotIn(prior, self.restore(c))
        self.record("K8 制造测试第五阶段结论已更正。\n原始记录不能使用。")
        self.assertNotIn(prior, self.restore(self.begin()))

    def test_user_correction_after_delivery_stops_the_previous_stage_shortcut(self):
        for timing in ("before", "after"):
            with self.subTest(timing=timing):
                prior = self.record(self.PRIOR, session=timing)
                if timing == "after":
                    self.begin(session=timing)
                with self.r.transaction():
                    event, _ = self.r._event(self.p, timing, "UserPromptSubmit",
                        {"prompt": "更正，K8 上一阶段测量无效，原记录不能使用。"}, outcome="reported")
                    self.r._work_capture_event(self.p, event["id"], self.workspace)
                if timing == "before":
                    self.begin(session=timing)
                self.assertNotIn(prior, self.restore(timing))

    def test_adjacent_stage_needs_both_topics_when_wording_is_sparse(self):
        for i, (text, expected) in enumerate((("测了扭矩上界，还需要选择采集点。", True),
                                               ("测了扭矩上界，已提交文档。", False),
                                               ("方案选择已完成。", True),
                                               ("仅确认选择位置。", False))):
            with self.subTest(text=text):
                session = f"sparse-{i}"
                prior = self.record("K8 制造测试第五阶段已完成。\n" + text, session=session)
                self.assertEqual(prior in self.restore(self.begin(session=session)), expected)

    def test_first_tool_after_resume_only_one_worker_receives_the_previous_stage(self):
        prior = self.record(self.PRIOR)
        self.r.handle_hook({"hook_event_name": "SessionStart", "session_id": "reader",
                            "source": "resume", "cwd": str(self.workspace)})
        c = self.begin()
        second = Runtime(self.r.home)
        self.addCleanup(second.close)
        first = []
        original = self.r.search
        def run_other(*args, **kwargs):
            result = original(*args, **kwargs)
            first.append(second._context(self.p, c, workspace=self.workspace, tool_only=True))
            return result
        with patch.object(self.r, "search", run_other):
            later = self.r._context(self.p, c, workspace=self.workspace, tool_only=True)
        self.assertIn(prior, first[0])
        self.assertNotIn(prior, later)
        self.assertNotIn(prior, self.r._context(self.p, c, workspace=self.workspace, tool_only=True))

    def test_no_history_probe_on_clear_missing_input_or_unrelated_tools(self):
        self.record(self.PRIOR)
        c = self.begin()
        with patch.object(self.r, "_previous_stage_row", side_effect=AssertionError("unexpected probe")):
            self.restore(c, raw={"source": "clear", "hook_event_name": "SessionStart"})
            self.r._context(self.p, c, workspace=self.workspace, tool_only=True)
            self.r._context(self.p, c, workspace=self.workspace, _query_available=False)
            self.restore(c, query="对比 K8 和 K3 的第六阶段扭矩采样。")

    def test_prior_without_boundary_and_current_task_handoff_priority(self):
        prior = self.record(self.PRIOR)
        c = self.begin(self.OBJECTIVE)
        self.assertIn(prior, self.restore(c))
        task = self.r.task(self.p, c)
        with self.r.transaction():
            event, _ = self.r._event(self.p, c, "Stop", {
                "last_assistant_message": "已经确认记录。下一步必须复核仪器。"},
                task_id=task["id"], task_revision=task["revision"], outcome="reported")
            fresh = self.r._work_capture_event(self.p, event["id"], self.workspace)
        self.r.config["work_memory"]["max_items"] = 1
        output = self.restore(c)
        self.assertIn(fresh["memory_id"], output)
        self.assertNotIn(prior, output)

    def test_no_spurious_exposure_if_the_index_cannot_fit(self):
        prior = self.record(self.PRIOR)
        c = self.begin()
        self.r.config["work_memory"]["max_context_chars"] = 80
        self.assertNotIn(prior, self.restore(c))
        self.assertFalse(self.r.db.execute("SELECT 1 FROM work_exposures WHERE memory_id=?", (prior,)).fetchone())

    def test_optional_probe_failure_does_not_remove_regular_evidence(self):
        old = self.record("K8 制造测试第二阶段结论。\n" + self.GOAL)
        c = self.begin()
        with patch.object(self.r, "_latest_stage_match", side_effect=sqlite3.OperationalError("interrupted")):
            self.assertIn(old, self.restore(c))

    def test_delivery_revalidation_drops_newly_invalidated_source(self):
        prior = self.record(self.PRIOR)
        c = self.begin()
        check = self.r.work_validate_items
        seen = []
        def changed(project, items, **kwargs):
            seen.extend(item["memory_id"] for item in items)
            self.r.db.execute("UPDATE events SET outcome='invalidated' WHERE project=? AND id="
                              "(SELECT event_id FROM work_memories WHERE project=? AND id=?)",
                              (self.p, self.p, prior))
            return check(project, items, **kwargs)
        with patch.object(self.r, "work_validate_items", changed):
            self.assertNotIn(prior, self.restore(c))
        self.assertIn(prior, seen)
        self.assertFalse(self.r.db.execute("SELECT 1 FROM work_exposures WHERE memory_id=?", (prior,)).fetchone())
