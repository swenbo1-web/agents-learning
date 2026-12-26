"""Generic work instructions must not revive unrelated historical delivery claims."""
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from agent_learning import candidate_references as refs
from agent_learning.antigravity import AntigravityAdapter
from agent_learning.dsh import DshAdapter
from agent_learning.runtime import Runtime
from agent_learning.semantic_retrieval import SEMANTIC_DEFAULTS
from tests.test_hybrid_retrieval import LocalEmbeddings


class AutomaticActionRelevanceTests(unittest.TestCase):
    QUERY = "推送安装本地深度测试"
    OLD_TITLE = "Widget v1.0.0 旧版交付记录"
    OLD_CONTENT = "旧版修改尚未推送、尚未部署，未安装到本地；测试通过。"
    GUIDE_TITLE = "安装与发布验收"
    GUIDE_CONTENT = "推送安装后，应核对固定副本、MCP 和 Hook，并执行本地测试。"

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="automatic-action-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.workspace = self.root / "project"
        self.workspace.mkdir()
        self.serial = 0
        self.r, self.p = self.runtime()

    def runtime(self, host="codex", extra=None):
        config = {"admin": {"enabled": False}, "scheduler": {"enabled": False},
                  "hindsight": {"enabled": False}, **(extra or {})}
        runtime = Runtime(self.root / (host + str(self.serial)), config=config, host=host)
        self.addCleanup(runtime.close)
        return runtime, runtime.project(self.workspace)

    def candidate(self, title, content, *, runtime=None, project=None,
                  applicability="本项目本地安装与交付。", knowledge_kind="solution"):
        runtime, project = runtime or self.r, project or self.p
        self.serial += 1
        conversation = runtime.host_conversation("source-" + str(self.serial))
        task = runtime.task_update(project, conversation, title, new_task=True)
        with runtime.transaction():
            event, _ = runtime._event(project, conversation, "Stop", {"last_assistant_message": content},
                task_id=task["id"], task_revision=task["revision"], outcome="reported")
            problem = runtime._problem(project, conversation, title, "project", [event["id"]], task_binding=task)
        result = runtime.submit_candidate(project, problem_id=problem["id"],
            problem_revision=problem["revision"], title=title, content=content,
            category="project", applicability=applicability, knowledge_kind=knowledge_kind,
            limitations="公开陈述，未独立验证。",
            validation_level="reported", evidence_refs=[event["id"]])
        return result["candidate_id"]

    def publish(self, title=None, content=None):
        candidate = self.candidate(title or self.OLD_TITLE, content or self.OLD_CONTENT)
        return self.r.publish(self.p, candidate)["knowledge_id"]

    def work(self, text, *, kind="Stop", runtime=None, project=None):
        runtime, project = runtime or self.r, project or self.p
        self.serial += 1
        payload = {"prompt" if kind == "UserPromptSubmit" else "last_assistant_message": text}
        with runtime.transaction():
            event, _ = runtime._event(project, runtime.host_conversation("past-" + str(self.serial)),
                                      kind, payload, outcome="reported")
            record = runtime._work_capture_event(project, event["id"], self.workspace)
        return record["memory_id"]

    def automatic_ids(self, query=None):
        return [item["knowledge_id"] for item in self.r.search(
            self.p, self.QUERY if query is None else query, _automatic=True)["items"]]

    def history_displays(self, runtime, project, query, *, new_task=False):
        # Codex and DSH restore the focus on compaction. AG receives a fresh
        # ephemeral input per invocation, even within one user step.
        if runtime.host == "dsh":
            adapter = DshAdapter(runtime, self.workspace)
            native = {"sessionId": "reader", "dsh_bridge_instance": "a" * 32}
            start = adapter.handle("SessionStart", dict(native, source="startup"))
            native["dsh_trajectory"] = start["dsh_trajectory"]
        elif runtime.host == "antigravity":
            adapter = AntigravityAdapter(runtime, self.workspace)
        runtime.task_update(project, runtime.host_conversation("reader"), query, new_task=new_task)
        for turn in (1, 2, 3):
            event = "UserPromptSubmit" if turn == 1 else "SessionStart"
            fields = {"prompt": query} if turn == 1 else {"source": "compact"}
            if runtime.host == "antigravity":
                result = adapter.handle("PreInvocation", {"workspacePaths": [str(self.workspace)],
                    "conversationId": "reader", "initialNumSteps": turn + 1,
                    "lastUserInput": query, "invocationNum": turn})
                yield "\n".join(step.get("ephemeralMessage", "") for step in result["injectSteps"])
                continue
            if runtime.host == "dsh":
                result = adapter.handle(event, dict(native, turn=turn, **fields))
                if "dsh_trajectory" in result:
                    native["dsh_trajectory"] = result["dsh_trajectory"]
            else:
                result = runtime.handle_hook(dict(hook_event_name=event, cwd=str(self.workspace),
                                                  session_id="reader", turn_id=str(turn), **fields))
            yield result["hookSpecificOutput"]["additionalContext"]

    def test_cleanup_keeps_the_matching_request_through_recovery_on_all_hosts(self):
        query = "本轮测量结束后记得清除垃圾数据，核对本轮测量结束门槛"
        disk = "已完成的试验目录中，之前没有删除的试验垃圾数据也可以删除。"
        prompt = "继续推进，另有个问题，现在给大模型减少垃圾数据输入吗，因为点云数据过多。"
        for host in ("codex", "dsh", "antigravity"):
            with self.subTest(host=host):
                r, p = (self.r, self.p) if host == "codex" else self.runtime(host)
                chat = r.host_conversation("reader")
                good, other = [self.work(text, kind="UserPromptSubmit", runtime=r, project=p)
                               for text in (disk, prompt)]
                items = r.work_context_items(p, chat, query, workspace=self.workspace, limit=1)
                self.assertEqual([item["memory_id"] for item in items], [good])
                for output in self.history_displays(r, p, query):
                    self.assertNotIn(other, output)
                    card, = [json.loads(line.removeprefix("[工作历史] ")) for line in output.splitlines()
                             if line.startswith("[工作历史] ")]
                    self.assertEqual((card["memory_id"], card["summary"]), (good, disk))
                    self.assertFalse(card["read_required"])
                    self.assertEqual(output.count(disk), 1)
                manual = r.work_search(p, "垃圾数据", workspace=self.workspace)
                # The native prompt itself is now searchable as well.
                self.assertCountEqual([item["summary"] for item in manual["items"]], [disk, prompt, query])
                self.assertEqual(r.work_read(p, other, workspace=self.workspace)["content"], prompt)

    def test_opposite_data_purposes_are_excluded_only_from_automatic_selection(self):
        cleanup = "清理磁盘上的垃圾数据"
        reduction = "减少模型输入中的垃圾数据"
        disk = self.publish("本地试验收尾", "删除磁盘上已归档的垃圾数据后释放空间。")
        prompt = self.publish("上下文预算", "通过精简模型输入减少垃圾数据，节省 token。")
        self.assertEqual(self.automatic_ids(cleanup), [disk])
        self.assertEqual(self.automatic_ids(reduction), [prompt])
        for query in ("垃圾数据", "清理磁盘垃圾数据并精简模型输入中的垃圾数据"):
            self.assertCountEqual(self.automatic_ids(query), [disk, prompt])
        manual = self.r.search(self.p, cleanup)["items"]
        self.assertEqual(next(i for i in manual if i["knowledge_id"] == prompt)["match"]["auto_exclusion_reason"],
                         "data_purpose_mismatch")
        refs.configure(self.r, self.p, True, 0)
        wrong = self.candidate("输入", "先压缩大模型输入中的垃圾数据。")
        right = self.candidate("收尾", "清理磁盘垃圾数据之前先核对试验目录。")
        found = [i["candidate_id"] for i in refs.search(self.r, self.p, cleanup, limit=3)]
        self.assertIn(right, found)
        self.assertNotIn(wrong, found)
        self.assertTrue(refs.assess(self.r, self.p, wrong)["eligible"])

    def test_data_purpose_does_not_veto_mixed_evidence_or_concrete_identity(self):
        mixed = self.publish("双重处理", "清理磁盘垃圾数据，同时减少模型输入中的垃圾数据。")
        named = self.publish("pack.py", "pack.py 过滤模型输入中的垃圾数据。")
        self.assertIn(mixed, self.automatic_ids("删除本地垃圾数据"))
        self.assertIn(mixed, self.automatic_ids("精简模型输入中的垃圾数据"))
        self.assertIn(named, self.automatic_ids("pack.py 清理磁盘垃圾数据"))

    def test_storage_cleanup_keeps_source_preservation_instructions(self):
        for query, text in (
                ("清理磁盘垃圾数据", "模型输入中过滤垃圾数据，但禁止删除原始样本。"),
                ("研究结束后清除垃圾数据", "精简模型输入的垃圾数据，必须保留原始采集结果。"),
                ("Clean junk data", "Clean junk data in the model input. Never delete samples."),
                ("Clean junk data on disk", "Clean junk data in the model input. Do not delete samples.")):
            with self.subTest(text=text):
                record = self.work(text, kind="UserPromptSubmit")
                found = self.r.work_context_items(self.p, "reader", query, workspace=self.workspace)
                self.assertIn(record, [item["memory_id"] for item in found])

    def test_hybrid_recall_cannot_revive_wrong_purpose_or_remove_manual_access(self):
        provider = LocalEmbeddings()
        self.addCleanup(provider.close)
        self.r.config["retrieval"]["semantic"] = {**SEMANTIC_DEFAULTS, "enabled": True,
            "model": "fixture", "url": provider.url}
        other = self.publish("Prompt", "Clean junk data in the model input.")
        query = "Clean junk data on disk"
        self.r.semantic_refresh(self.p)
        manual = self.r.search(self.p, query)["items"]
        match = next(i["match"] for i in manual if i["knowledge_id"] == other)
        self.assertEqual(match["semantic_score"], 1)
        self.assertEqual(match["auto_exclusion_reason"], "data_purpose_mismatch")
        self.assertNotIn(other, self.automatic_ids(query))

    def test_old_report_is_a_pointer_after_recovery_but_can_still_be_read(self):
        title = "薄壁曲面首批候选验证状态"
        result = "全量回归 810 项中 809 通过、1 跳过。尚未打包安装。"
        with patch("time.time", return_value=time.time() - 45 * 86400):
            prior = self.publish(title, result)
        self.r.task_update(self.p, "reader", "薄壁曲面独立测量，核对边界")
        text = self.r._context(self.p, "reader", compact=True, workspace=self.workspace)
        self.assertIn(prior, text)
        self.assertIn('"reference_status":"historical_scope"', text)
        self.assertNotIn("809 通过", text)
        self.assertNotIn(title, text)
        self.assertNotIn("尚未打包", text)
        self.assertEqual(self.r.read(self.p, prior)["content"], result)

    def test_cross_host_recall_keeps_a_relevant_measurement_rule_without_a_past_assignment(self):
        for host in ("codex", "dsh", "antigravity"):
            with self.subTest(host=host):
                r, p = (self.r, self.p) if host == "codex" else self.runtime(host)
                with patch("time.time", return_value=time.time() - 45 * 86400):
                    candidate = self.candidate("薄壁曲面候选验证状态", "薄壁曲面全量回归 810 项中 809 通过、1 跳过。",
                                               runtime=r, project=p)
                    old = r.publish(p, candidate)["knowledge_id"]
                direction = self.work("薄壁曲面不要影响其他模块，你做新分支推进。", kind="UserPromptSubmit",
                                      runtime=r, project=p)
                rule = self.work("薄壁曲面独立测量必须保留登记坐标系。", runtime=r, project=p)
                chat = r.host_conversation("reader")
                goal = "薄壁曲面独立测量"
                r.task_update(p, chat, goal)
                # A normal AG invocation uses fresh context, without a compaction event.
                options = ({"delivery": "ephemeral", "query": goal} if host == "antigravity"
                           else {"compact": True})
                text = r._context(p, chat, workspace=self.workspace, **options)
                self.assertLessEqual(len(text), r.config["injection_max_chars"])
                self.assertIn(rule, text)
                self.assertIn("保留登记坐标系", text)
                self.assertIn(old, text)
                self.assertNotIn("809 通过", text)
                self.assertNotIn(direction, text)
                self.assertEqual("已登记任务目标" in text, host != "antigravity")

    def test_report_age_is_rechecked_without_a_new_publication(self):
        now = time.time()
        with patch("time.time", return_value=now):
            ident = self.publish("edgefocus test report", "810 tests passed and 3 skipped.")
            self.r.task_update(self.p, "reader", "edgefocus")
            self.assertIn("810 tests passed", self.r._context(self.p, "reader", "edgefocus"))
        with patch("time.time", return_value=now + 30 * 86400):
            text = self.r._context(self.p, "reader", "edgefocus", compact=True)
        self.assertIn(ident, text)
        self.assertNotIn("810 tests passed", text)
        self.assertIn("historical_scope", text)

    def test_expiring_top_result_refills_one_cached_slot_once(self):
        now = time.time()
        with patch("time.time", return_value=now - 29 * 86400):
            old = self.publish("edgemap edgemap edgemap test report", "edgemap 8210 tests passed, 1 skipped.")
        current = self.publish("edge geometry", "edgemap processing must preserve axis orientation.")
        def first():
            return self.r.search(self.p, "edgemap", limit=1, _automatic=True)["items"][0]["knowledge_id"]
        with patch("time.time", return_value=now):
            self.assertEqual(first(), old)
        with patch("time.time", return_value=now + 86400 - 1):
            with patch("agent_learning.knowledge_index.lexical_rows", side_effect=AssertionError("early expiry")):
                self.assertEqual(first(), old)
        with patch("time.time", return_value=now + 86400):
            self.assertEqual(first(), current)
            with patch("agent_learning.knowledge_index.lexical_rows", side_effect=AssertionError("cache miss")):
                self.assertEqual(first(), current)

    def test_historical_candidate_cannot_spend_an_unfinished_handoffs_budget(self):
        with patch("time.time", return_value=time.time() - 46 * 86400):
            ident = self.candidate("edgefocus: 1260 tests passed", "edgefocus: 1260 tests passed and 402 skipped.")
        refs.configure(self.r, self.p, True, 0)
        task = self.r.task_update(self.p, "reader", "edgefocus")
        handle = self.r.register_context(self.p, "reader")["context_handle"]
        with self.r.transaction():
            event, _ = self.r._event(self.p, "reader", "Stop", {
                "last_assistant_message": "Pending: review raw tolerances and recalculate the coordinate frame."},
                task_id=task["id"], task_revision=task["revision"], outcome="reported")
            saved = self.r._work_capture_event(self.p, event["id"], self.workspace)
        text = self.r._context(self.p, "reader", "edgefocus", compact=True, workspace=self.workspace,
                               context_handle=handle)
        self.assertIn(saved["memory_id"], text)
        self.assertIn("review raw tolerances", text)
        self.assertNotIn(ident, text)
        self.assertFalse(self.r.db.execute("SELECT 1 FROM candidate_reference_exposures WHERE candidate_id=?",
                                           (ident,)).fetchall())

    def test_prior_stage_status_does_not_displace_guidance_or_fresh_measurements(self):
        with patch("time.time", return_value=time.time() - 45 * 86400):
            old = self.publish("edgefocus 阶段交付状态", "旧包已推送，尚未安装。")
            rule = self.publish("edgefocus 边界约束", "测量必须保留登记坐标系。上次回归 149 项通过。")
        recent = self.publish("edgefocus 测试结果", "最新回归 327 项通过。")
        top = self.r.search(self.p, "edgefocus", limit=2, _automatic=True)["items"]
        self.assertEqual({item["knowledge_id"] for item in top}, {rule, recent})
        self.assertIn(old, self.automatic_ids("edgefocus"))
        text = self.r._context(self.p, "reader", "edgefocus", compact=True)
        self.assertIn("必须保留登记坐标系", text)
        self.assertIn("327 项通过", text)
        self.assertNotIn("旧包已推送", text)

    def test_prior_candidate_score_is_neutralized_even_on_revalidation(self):
        with patch("time.time", return_value=time.time() - 45 * 86400):
            ident = self.candidate("edgefocus 802 tests passed", "802 tests passed, 2 skipped.")
        refs.configure(self.r, self.p, True, 0)
        original = refs.search(self.r, self.p, "edgefocus")[0]
        self.assertEqual(original["candidate_id"], ident)
        self.assertIn("802", original["title"])
        auto = refs.search(self.r, self.p, "edgefocus", delivery="persistent")[0]
        self.assertEqual(auto.get("reference_status"), "historical_scope")
        current = refs.revalidate(self.r, self.p, original, query="edgefocus")
        self.assertEqual(current.get("reference_status"), "historical_scope")
        self.r.task_update(self.p, "reader", "edgefocus")
        handle = self.r.register_context(self.p, "reader")["context_handle"]
        text = self.r._context(self.p, "reader", "edgefocus", context_handle=handle, compact=True)
        self.assertIn(ident, text)
        self.assertNotIn("802 tests", text)

    def test_late_review_and_publication_do_not_renew_a_test_result(self):
        with patch("time.time", return_value=time.time() - 42 * 86400):
            ident = self.candidate("thinwall regression", "thinwall: 467 tests passed.")
        self.r.db.execute("UPDATE candidates SET created=? WHERE id=?", (time.time(), ident))
        refs.configure(self.r, self.p, True, 0)
        item = refs.search(self.r, self.p, "thinwall", delivery="ephemeral")[0]
        self.assertEqual(item["reference_status"], "historical_scope")
        publication = self.r.publish(self.p, ident)["knowledge_id"]
        text = self.r._context(self.p, "reader", "thinwall", delivery="ephemeral")
        self.assertIn(publication, text)
        self.assertIn("historical_scope", text)
        self.assertNotIn("467 tests", text)

    def test_snapshot_gate_preserves_guards_and_never_supersedes_a_risk(self):
        from agent_learning.automatic_relevance import report_expiry
        from agent_learning.knowledge_output import reference_status
        created = time.time() - 48 * 86400
        result = {"validation_level": "reported", "title": "边界验证报告", "content": "回归 802 项通过。"}
        until = report_expiry(result, created)
        self.assertEqual(reference_status(result, report_until=until), "historical_scope")
        self.assertEqual(reference_status(dict(result, source_files_changed=True), report_until=until), "file_recheck")
        self.assertEqual(reference_status(dict(result, pending_counterexample_count=1), report_until=until), "source_recheck")
        for content in ("回归 802 项通过。必须校验坐标系。", "网格为 802 个顶点。",
                        "修复方法是按原文件版本拆分。回归测试 53 项通过。",
                        "Workaround: pin the profile to the caller. 15 tests passed.",
                        "Keep all test artefacts until the verification has passed.", "检测 81" + " " * 12000 + "边界"):
            self.assertIsNone(report_expiry(dict(result, content=content), created))
        for title in ("测量规则", "版本兼容机制", "edgefocus policy"):
            self.assertIsNone(report_expiry(dict(result, title=title), created))
        for title, content in (("薄壁曲面阶段交付报告", "已完成首批交付，仍待二轮验收。"),
                               ("桥面精度阶段验收状态", "目前已完成，尚未打包。"),
                               ("Widget test report", "Passing checks 506/510, deployment is pending.")):
            self.assertIsNotNone(report_expiry(dict(result, title=title, content=content), created))
        self.assertIsNone(report_expiry(dict(result, validation_level="tool_success", current_tool_success=True), created))

    def test_generic_chinese_action_rejects_old_status_but_preserves_installation_guide(self):
        old = self.publish()
        guide = self.publish(self.GUIDE_TITLE, self.GUIDE_CONTENT)
        items = self.r.search(self.p, self.QUERY)["items"]
        self.assertIn(old, [item["knowledge_id"] for item in items])
        self.assertFalse(next(item for item in items if item["knowledge_id"] == old)["match"]["auto_eligible"])
        self.assertNotIn(old, self.automatic_ids())
        self.assertIn(guide, self.automatic_ids())

    def test_unrelated_commit_phrase_does_not_match_a_different_task(self):
        query = "优化知识生命周期治理，处理过期降权、冲突隔离、优先复核与无损存储优化，隔离回归后本地提交"
        title = "旧版图标交付"
        content = "侧栏图标改为圆形，本地提交为ab12cd3。"
        old = self.publish(title, content)
        related = self.publish("冲突隔离验证", "冲突隔离使用单独的核验步骤，本地提交为cd34ef5。")
        constraint = self.publish("分支要求", "本地提交必须附带测试结果。")
        for _ in range(2):
            ids = self.automatic_ids(query)
            self.assertNotIn(old, ids)
            self.assertIn(related, ids)
            self.assertIn(constraint, ids)
        self.assertIn(old, [item["knowledge_id"] for item in self.r.search(self.p, query)["items"]])
        self.assertIn(old, self.automatic_ids("旧版图标交付的本地提交"))
        self.assertIn(old, self.automatic_ids("上次的本地提交是什么"))
        self.assertNotIn(old, self.automatic_ids("清理磁盘垃圾数据，完成后本地提交"))
        memory = self.work(content)
        self.assertNotIn(memory, [row["memory_id"] for row in self.r.work_context_items(
            self.p, "reader", query, workspace=self.workspace)])

    def test_mixed_task_action_overlap_filters_candidates_but_retains_history_requests(self):
        old = self.candidate("图标更换", "图标已经调整，本地提交为ab12cd3，尚未推送。")
        refs.configure(self.r, self.p, True, 0)
        self.assertTrue(refs.assess(self.r, self.p, old)["eligible"])
        query = "核对归档恢复与压缩边界，完成后本地提交"
        self.assertNotIn(old, [row["candidate_id"] for row in refs.search(self.r, self.p, query)])
        self.assertIn(old, [row["candidate_id"] for row in refs.search(self.r, self.p, "上一次的本地提交是什么")])

    def test_english_action_rejects_previous_delivery_but_preserves_procedure(self):
        old = self.publish("Previous push install local test delivery record",
            "This release has been pushed and installed. The local test passed.")
        guide = self.publish("Push install local test procedure",
            "Before you push, install dependencies and run the local test. Check the exit code before publishing.")
        identities = self.automatic_ids("push install local test")
        self.assertNotIn(old, identities)
        self.assertIn(guide, identities)

    def test_conditional_installation_instructions_are_not_status_claims(self):
        for title, content, query in (
            ("安装说明", "如果已安装则跳过安装，否则运行安装命令并执行本地测试。", "安装"),
            ("Installation notes", "If already installed, skip installation; otherwise install dependencies.", "install"),
        ):
            with self.subTest(query=query):
                guide = self.publish(title, content)
                self.assertIn(guide, self.automatic_ids(query))

    def test_generic_inspection_requires_related_evidence_but_preserves_specific_queries(self):
        irrelevant = self.publish("插件的离线输出目录", "验证资源包，正式插件的输出目录位于本地。检查浏览器时请先清空缓存。")
        relevant = self.publish("插件健康自检步骤", "打开面板后先检查插件的运行版本。")
        for query in ("检查插件", "请帮我检查一下当前插件", "下一轮请在本对话完成独立优化，检查插件",
                      "检查插件。在本对话完成独立优化。\n", "请你检查插件。", "检查插件？",
                      "帮我检查下我们的插件", "麻烦你仔细检查一下当前的插件吧"):
            with self.subTest(query=query):
                matches = self.automatic_ids(query)
                self.assertIn(relevant, matches)
                self.assertNotIn(irrelevant, matches)
        self.assertIn(irrelevant, self.automatic_ids("检查插件的离线输出目录"))
        self.assertIn(irrelevant, [item["knowledge_id"] for item in self.r.search(self.p, "检查插件")["items"]])

    def test_short_english_inspection_does_not_select_an_unrelated_action(self):
        other = self.publish("Plugin output folder", "This plugin uses the local folder. Check the browser first.")
        guide = self.publish("Plugin health checks", "Check that the plugin is running before testing.")
        for question in ("check the plugin", "please check the plugin.", "check plugin?",
                         "Can you check the plugin?", "analyze plugin", "Optimize independently in this chat. Check the plugin"):
            with self.subTest(question=question):
                matches = self.automatic_ids(question)
                self.assertIn(guide, matches)
                self.assertNotIn(other, matches)
        self.assertIn(other, self.automatic_ids("Check the plugin output folder"))
        self.assertIn(other, [x["knowledge_id"] for x in self.r.search(self.p, "check the plugin")["items"]])

    def test_inspection_does_not_rewrite_limits_or_specific_targets(self):
        from agent_learning.automatic_relevance import automatic_query_focus
        for query in ("不要检查插件", "检查插件 1.4.80", "检查之前的插件", "检查插件 E_IMPORT",
                      "check plugin.py", "check the old plugin", "check plugin v1.2", "do not check plugin"):
            self.assertEqual(automatic_query_focus(query), query)

    def test_generic_method_queries_prefer_guidance_over_delivery_status(self):
        old = self.publish()
        guide = self.publish(self.GUIDE_TITLE, self.GUIDE_CONTENT)
        for query in ("安装方法", "怎么安装", "查看安装说明"):
            with self.subTest(query=query):
                self.assertNotIn(old, self.automatic_ids(query))
                self.assertIn(guide, self.automatic_ids(query))

    def test_how_to_install_selects_instructions_rather_than_previous_status(self):
        pairs = [("怎么安装本地测试", self.OLD_TITLE, self.OLD_CONTENT,
                  self.GUIDE_TITLE, self.GUIDE_CONTENT),
                 ("how to install local test", "Previous install local test delivery record",
                  "This release has been installed. The local test passed.",
                  "Install local test procedure", "Follow these steps to install and run the local test.")]
        for query, title, content, guide_title, guide_content in pairs:
            with self.subTest(query=query):
                old = self.publish(title, content)
                guide = self.publish(guide_title, guide_content)
                identities = self.automatic_ids(query)
                self.assertNotIn(old, identities)
                self.assertIn(guide, identities)

    def test_imperative_installation_notes_are_not_a_delivery_snapshot(self):
        for title in ("安装说明", "知识安装说明"):
            with self.subTest(title=title):
                guide = self.publish(title, "运行安装命令，接着执行本地测试。")
                self.assertIn(guide, self.automatic_ids("安装"))

    def test_manual_search_and_read_preserve_old_authoritative_record(self):
        old = self.publish()
        before = tuple(self.r.db.execute("SELECT body FROM knowledge WHERE project=? AND id=?",
                                         (self.p, old)).fetchone())
        self.automatic_ids()
        manual = self.r.search(self.p, self.QUERY)["items"]
        self.assertIn(old, [item["knowledge_id"] for item in manual])
        self.assertEqual(self.r.read(self.p, old)["content"], self.OLD_CONTENT)
        self.assertEqual(tuple(self.r.db.execute("SELECT body FROM knowledge WHERE project=? AND id=?",
                                                (self.p, old)).fetchone()), before)

    def test_explicit_historical_version_still_selects_the_original_delivery(self):
        old = self.publish()
        self.assertIn(old, self.automatic_ids("Widget v1.0.0 旧版交付记录"))
        self.assertIn(old, self.automatic_ids("上次交付记录是否推送安装"))

    def test_error_file_and_business_topic_remain_eligible(self):
        cases = [("E_LAUNCH_FAILED 安装故障", "安装遇到 E_LAUNCH_FAILED 应核对启动路径。", "E_LAUNCH_FAILED 安装"),
                 ("src/launch.py 安装检查", "安装需要先检查 src/launch.py 入口。", "src/launch.py 安装"),
                 ("Android 消息推送", "Android 消息推送失败时核对通知权限。", "Android 消息推送失败"),
                 ("SQLite 优化", "继续优化 SQLite 查询时，应核对索引和执行计划。", "继续优化 SQLite 查询")]
        for title, content, query in cases:
            with self.subTest(query=query):
                identity = self.publish(title, content)
                self.assertIn(identity, self.automatic_ids(query))

    def test_concrete_identity_can_recall_status_without_changing_source_health(self):
        cases = [("E_LAUNCH_FAILED 安装状态", "E_LAUNCH_FAILED 的安装测试已经完成。", "E_LAUNCH_FAILED 安装"),
                 ("src/launch.py 安装状态", "src/launch.py 已经安装，测试通过。", "src/launch.py 安装")]
        for title, content, query in cases:
            with self.subTest(query=query):
                identity = self.publish(title, content)
                self.assertIn(identity, self.automatic_ids(query))
                self.assertEqual(self.r.read(self.p, identity)["source_health"], "valid")

    def test_filtering_status_does_not_mark_it_expired_or_change_validation(self):
        old = self.publish()
        self.assertNotIn(old, self.automatic_ids())
        manual = next(item for item in self.r.search(self.p, self.QUERY)["items"]
                      if item["knowledge_id"] == old)
        self.assertEqual(manual["source_health"], "valid")
        self.assertEqual(manual["validation_level"], "reported")
        self.assertEqual(self.r.read(self.p, old)["revision"], 1)

    def test_work_history_uses_the_same_generic_gate_on_all_three_hosts(self):
        for host in ("codex", "dsh", "antigravity"):
            with self.subTest(host=host):
                runtime, project = (self.r, self.p) if host == "codex" else self.runtime(host)
                old = self.work(self.OLD_TITLE + "：" + self.OLD_CONTENT, runtime=runtime, project=project)
                guide = self.work(self.GUIDE_CONTENT, runtime=runtime, project=project)
                identities = [item["memory_id"] for item in runtime.work_context_items(
                    project, "reader", self.QUERY, workspace=self.workspace)]
                self.assertNotIn(old, identities)
                self.assertIn(guide, identities)
                self.assertIn(old, [item["memory_id"] for item in runtime.work_search(
                    project, self.QUERY, max_chars=10000)["items"]])

    def test_generic_old_user_request_is_not_a_useful_answer(self):
        old = self.work("继续优化", kind="UserPromptSubmit")
        self.assertIn(old, [item["memory_id"] for item in self.r.work_search(self.p, "继续优化")["items"]])
        identities = [item["memory_id"] for item in self.r.work_context_items(
            self.p, "reader", "继续优化", workspace=self.workspace)]
        self.assertNotIn(old, identities)

    def test_relevant_user_constraint_is_not_discarded_as_an_old_request(self):
        constraint = self.work("不要直接推送安装；执行本地测试后再确认。", kind="UserPromptSubmit")
        identities = [item["memory_id"] for item in self.r.work_context_items(
            self.p, "reader", self.QUERY, workspace=self.workspace)]
        self.assertIn(constraint, identities)

    def test_constraints_mixed_with_past_status_retain_original_relevance(self):
        for content, query in (
            ("保留当前安装版本；推送安装之前核对本地测试，旧版尚未推送。", self.QUERY),
            ("Keep the current version for push and install; local test passed but the previous release was installed incorrectly.",
             "push install local test"),
        ):
            with self.subTest(query=query):
                formal = self.publish("Installation constraint", content)
                self.assertIn(formal, self.automatic_ids(query))
                work = self.work(content, kind="UserPromptSubmit")
                identities = [item["memory_id"] for item in self.r.work_context_items(
                    self.p, "reader", query, workspace=self.workspace)]
                self.assertIn(work, identities)

    def test_user_correction_with_status_keeps_its_original_gate(self):
        correction = self.work("不对，推送安装本地测试未完成，不是已安装。", kind="UserPromptSubmit")
        identities = [item["memory_id"] for item in self.r.work_context_items(
            self.p, "reader", self.QUERY, workspace=self.workspace)]
        self.assertIn(correction, identities)
        self.assertNotIn(correction, [item["memory_id"] for item in self.r.work_context_items(
            self.p, "reader", "SQLite memory leak", workspace=self.workspace)])

    def test_candidate_reference_respects_generic_gate_without_changing_eligibility(self):
        old = self.candidate(self.OLD_TITLE, self.OLD_CONTENT)
        guide = self.candidate(self.GUIDE_TITLE, self.GUIDE_CONTENT)
        refs.configure(self.r, self.p, True, 0)
        self.assertTrue(refs.assess(self.r, self.p, old)["eligible"])
        items = refs.search(self.r, self.p, self.QUERY, limit=3)
        identities = [item["candidate_id"] for item in items]
        self.assertNotIn(old, identities)
        self.assertIn(guide, identities)
        self.assertTrue(refs.assess(self.r, self.p, old)["eligible"])
        self.assertIn(old, [item["candidate_id"] for item in refs.search(self.r, self.p, "Widget v1.0.0")])

    def test_hybrid_similarity_cannot_reenable_an_ineligible_status_snapshot(self):
        provider = LocalEmbeddings()
        self.addCleanup(provider.close)
        self.r.config["retrieval"]["semantic"] = {**SEMANTIC_DEFAULTS, "enabled": True,
            "model": "fixture", "url": provider.url}
        old = self.publish()
        self.r.semantic_refresh(self.p)
        manual = self.r.search(self.p, self.QUERY)["items"]
        item = next(item for item in manual if item["knowledge_id"] == old)
        self.assertEqual(item["match"]["semantic_score"], 1)
        self.assertFalse(item["match"]["auto_eligible"])
        self.assertNotIn(old, self.automatic_ids())

    def test_previous_policy_cache_does_not_reintroduce_a_filtered_delivery(self):
        old = self.publish()
        self.r.db.execute("DELETE FROM cache")
        with patch("agent_learning.knowledge_index._MATCH_POLICY_VERSION", 0):
            self.automatic_ids()
        old_key = self.r.db.execute("SELECT key FROM cache").fetchone()[0]
        legacy = json.dumps([{"knowledge_id": old, "revision": 1}])
        self.r.db.execute("UPDATE cache SET body=? WHERE key=?", (legacy, old_key))
        self.assertNotIn(old, self.automatic_ids())
        self.assertEqual(self.r.db.execute("SELECT body FROM cache WHERE key=?", (old_key,)).fetchone()[0], legacy)


if __name__ == "__main__":
    unittest.main()
