"""Automatic delivery respects the requested subject across evidence channels."""
import json
import unittest
from unittest.mock import patch

from agent_learning import candidate_references, knowledge_index
from tests import test_context_dedup as fixtures


class SolutionDeliveryTests(unittest.TestCase):
    setUp = fixtures.ContextDedupTests.setUp
    source = fixtures.ContextDedupTests.source
    context = fixtures.ContextDedupTests.context
    CONTENT = "offline evidence"

    def solution(self, title, scope, *, pending=False, content=None):
        content = content or f"{title}，请在{scope}中按格式 K9 解析并读取数据。"
        src = self.source(content, capture=False, observed=not pending)
        refs = [src["event"]["id"]]
        problem = self.r.feedback(self.p, src["conversation"], title, category="operation", event_refs=refs)
        candidate = self.r.submit_candidate(self.p, problem_id=problem["id"], problem_revision=problem["revision"],
            title=title, content=content, applicability=scope, limitations="仅限指定业务和版次。",
            category="operation", knowledge_kind="solution", validation_level="reported" if pending else "tool_success",
            evidence_refs=refs)
        if pending:
            return candidate["candidate_id"]
        return self.r.publish(self.p, candidate["candidate_id"])["knowledge_id"]

    def shown(self, query, *, compact=True):
        return [c["knowledge_id"] for c in fixtures.ContextDedupTests.formal_cards(self.context(query, compact=compact))]

    def test_only_selected_product_including_negative_numeric_identifier(self):
        want = self.solution("maple 日报读取列数异常", "maple 日报 第二版")
        self.solution("shore7 日报读取列数异常", "shore7 日报 第二版")
        for q in ("排除 shore7，只查 maple 日报读取列数异常", "不是 shore7，排查 maple 日报读取列数异常",
                  "修复 maple 日报读取列数异常，排除 shore7"):
            with self.subTest(q=q):
                self.assertEqual(self.shown(q), [want])
        for q in ("maple 日报读取列数异常已解决。仅更新菜单", "忽略 maple 日报读取列数异常，修复页脚",
                  "不用检查 maple 日报读取列数异常，改界面颜色", "不是 maple 日报读取列数异常，而是接口权限"):
            with self.subTest(q=q):
                self.assertEqual(self.shown(q), [])
        self.assertTrue(self.r.search(self.p, "shore7 日报读取列数异常")["items"])

    def test_requested_edition_excludes_disclaimed_one_and_ambiguous_conflicts(self):
        first = self.solution("larch 日报读取列数异常", "larch 日报 第二版")
        self.solution("larch 日报读取列数异常", "larch 日报 第十二版")
        for q in ("larch 日报读取列数异常，只查第二版，不使用第十二版", "larch 日报读取列数异常 版本 2",
                  "larch v2 日报读取列数异常", "larch 日报读取列数异常，不使用第十二版，只看第2版"):
            with self.subTest(q=q):
                self.assertEqual(self.shown(q), [first])
        for q in ("larch 日报读取列数异常", "larch 日报读取列数异常 版本 6", "larch v7 日报读取列数异常",
                  "larch 第2版与第12版日报读取列数异常", "larch v2.1 日报读取列数异常",
                  "larch 日报读取列数异常，只查第二版，不使用第2版"):
            with self.subTest(q=q):
                self.assertEqual(self.shown(q), [])
        self.assertEqual(len(self.r.search(self.p, "larch 日报读取列数异常")["items"]), 2)

    def test_edition_in_an_unrelated_closed_problem_does_not_erase_active_topic(self):
        self.solution("frost 导入列数异常", "frost 导入 第三版")
        current = self.solution("fern 下载超时", "fern 下载 第二版")
        self.assertEqual(self.shown("frost 第三版 导入列数异常已解决，请查 fern 下载超时"), [current])

    def test_manual_search_prefers_requested_edition_before_limit_and_on_cache_hit(self):
        title = "lichen 对账单导入列数异常"
        ids = {word: self.solution(title, f"lichen 对账单 第{number}版",
                                    content=f"按格式 B{number} 读取并解析对账单。")
               for word, number in (("二", 2), ("三", 3), ("十二", 12))}
        for word, expected in ids.items():
            query = f"lichen 第{word}版 对账单导入列数异常"
            with self.subTest(edition=word):
                for limit in (1, 1, 3, 3):
                    items = self.r.search(self.p, query, limit=limit)["items"]
                    self.assertEqual(items[0]["knowledge_id"], expected)
                    self.assertEqual(len(items), limit)
                    if limit == 3:
                        self.assertEqual({i["knowledge_id"] for i in items}, set(ids.values()))
                        self.assertTrue(all(i["match"]["auto_exclusion_reason"] == "edition_mismatch"
                                            for i in items[1:]))
                self.assertEqual(self.shown(query), [expected])
                for other in (f"{title}，只查第{word}版，不使用第六版", f"不使用第六版，{query}"):
                    selected = self.r.search(self.p, other, limit=3)["items"]
                    self.assertEqual(selected[0]["knowledge_id"], expected)
                    self.assertEqual({i["knowledge_id"] for i in selected}, set(ids.values()))
        self.assertEqual(self.shown(title), [])

    def test_manual_edition_ties_require_positive_unambiguous_product_and_version(self):
        from agent_learning.solution_scope import named_query, requested_edition

        body = {"title": "lichen 获取回执超时", "applicability": "lichen 回执 第2版"}
        for query in ("lichen 第二版 获取回执", "lichen v2 回执", "lichen 回执 版本 2"):
            self.assertTrue(requested_edition(body, named_query(query)))
        for query in ("lichen 回执", "lichen 第二版与第三版", "lichen 不使用第二版",
                      "lichen v2 不适用", "lichen v2.1 回执", "lichen12 第二版"):
            with self.subTest(query=query):
                self.assertFalse(requested_edition(body, named_query(query)))
        q = named_query("lichen 第二版 获取回执")
        for change in ({"title": "lichen 第三版 获取回执超时"}, {"applicability": "lichen 第二版除外"},
                       {"applicability": "lichen 第二版和第三版"}, {"applicability": "far 第2版"},
                       {"title": "lichen12 获取回执超时"}, {"knowledge_kind": "fact"}):
            with self.subTest(change=change):
                self.assertFalse(requested_edition({**body, **change}, q))

    def test_manual_edition_tie_break_never_displaces_an_exact_error_code(self):
        self.solution("lichen 获取回执超时", "lichen 回执 第2版")
        specific = self.solution("lichen 获取回执超时", "lichen 回执 第3版", content="检查 E_RECEIPT_DELAY 的错误记录")
        query = "lichen 第二版 获取回执超时 E_RECEIPT_DELAY"
        item = self.r.search(self.p, query, limit=1)["items"][0]
        self.assertEqual(item["knowledge_id"], specific)
        self.assertFalse(item["match"]["auto_eligible"])
        self.assertEqual(self.shown(query), [])

    def test_explicitly_rejected_edition_is_not_a_positive_anchor(self):
        title = "willow 任务同步超时"
        current = self.solution(title, "willow 任务同步 第四版")
        for clause in ("非第四版", "不查第4版", "不要用 v4", "v4 不适用", "不用第四版", "不考虑版本：4"):
            with self.subTest(clause=clause):
                self.assertEqual(self.shown(title + "，" + clause), [])
                self.assertEqual(self.shown(title + "，" + clause + "，只看第四版"), [])
        for clause in ("第5版不适用，只查第四版", "不是第五版，v4", "第四版是否适用？"):
            with self.subTest(clause=clause):
                self.assertEqual(self.shown(title + "，" + clause), [current])

    def test_negation_bound_to_a_version_does_not_depend_on_a_clause_split(self):
        title = "meadow19 调拨申请超时"
        item = self.solution(title, "适用范围：meadow19 调拨申请，第四版")
        for suffix in ("，但不使用第4版", " 不采用 v4 的配置", " 不要用版本 4 的参数",
                       " 目前排除第四版", " 当前版本 4 不适用。", "，此次不用第4版"):
            with self.subTest(suffix=suffix):
                self.assertEqual(self.shown(title + suffix), [])
        for q in ("meadow19 第4版的调拨申请请求一直卡着不返回，怎么查？",
                  "meadow19 第4版调拨申请超时，不要用管理员账户", title + "，第四版不支持导出怎么办？"):
            with self.subTest(q=q):
                self.assertEqual(self.shown(q), [item])
        self.assertIn(item, [row["knowledge_id"] for row in self.r.search(self.p, title + "，但不使用第4版")["items"]])

    def test_inverse_action_cannot_use_the_only_indexed_forward_solution(self):
        for action, inverse in (("订阅", "取消订阅"), ("绑定", "解除绑定"), ("登录", "退出登录")):
            item = self.solution(f"pearl {action}超时", f"pearl {action}流程")
            for symptom in ("超时", "一直转圈"):
                with self.subTest(inverse=inverse, symptom=symptom):
                    self.assertEqual(self.shown(f"pearl {inverse}{symptom}"), [])
                    self.assertEqual(self.shown(f"pearl {action}{symptom}"), [item])
        self.assertEqual(self.shown("pearl 退出登录后，重新登录超时"), [item])

    def test_english_action_boundary_and_manual_lookup(self):
        item = self.solution("clover install timeout", "only for clover install")
        self.assertEqual(self.shown("clover install timeout"), [item])
        for q in ("clover uninstall timeout", "clover startup timeout", "ignore clover install timeout"):
            with self.subTest(q=q):
                self.assertEqual(self.shown(q), [])
        self.assertTrue(self.r.search(self.p, "clover install timeout")["items"])

    def test_mixed_language_titles_cannot_substitute_a_different_product(self):
        title = "spruce Webhook 重复处理订单"
        item = self.solution(title, "spruce 支付系统回调", content="按事件编号确认回执，不重复处理。")
        self.assertEqual(self.shown(title), [item])
        self.assertEqual(self.shown("其他项目 willow Webhook 重复处理订单"), [])
        self.assertTrue(self.r.search(self.p, "其他项目 willow Webhook 重复处理订单")["items"])

    def test_shared_environment_is_not_an_independent_problem_phrase(self):
        item = self.solution("luna 本地端口同步", "luna 桌面测试服务", content="测试时使用启动回执刷新端口。")
        self.assertEqual(self.shown("luna 测试服务如何更换字体？"), [])
        self.assertEqual(self.shown("luna 测试服务如何通过启动回执刷新端口？"), [item])
        self.assertEqual(self.shown("luna 测试服务的端口是哪次启动决定的？"), [item])

    def test_explicit_presentation_changes_do_not_retrieve_the_business_procedure(self):
        self.solution("bay 订单结算延迟", "bay 订单结算服务", content="按订单编号核对提交时刻和入账时间。")
        for q in ("bay 订单结算按钮移到右侧", "bay 订单结算调整配色", "bay 如何按订单编号排序"):
            with self.subTest(q=q):
                self.assertEqual(self.shown(q), [])
        ui = self.solution("bay 订单结算按钮布局", "bay 订单结算界面", content="调整按钮位置时确保小窗口仍可见。")
        self.assertEqual(self.shown("bay 订单结算按钮移到右侧"), [ui])

    def test_a_shared_title_and_scope_prefix_is_not_the_reported_problem(self):
        title = "juniper 打印面单缺失条码"
        key = self.solution(title, "适用范围：juniper 打印面单",
                            content="启用条码图层，核对模板编号和预览结果。")
        for q in ("juniper 打印面单的页边距太窄", "juniper 打印面单为什么出现重影？", "juniper 打印面单缺失日期",
                  "juniper 打印面单，补个快捷入口", "juniper 打印面单总是报错"):
            with self.subTest(q=q):
                self.assertEqual(self.shown(q), [])
                self.assertIn(key, [s["knowledge_id"] for s in self.r.search(self.p, q)["items"]])
        for q in (title, "juniper 打印面单时怎么没条码？", "juniper 打印面单怎样启用条码图层？",
                  "juniper 打印面单，如何核对模板编号？"):
            with self.subTest(q=q):
                self.assertEqual(self.shown(q), [key])

    def test_compound_area_can_include_a_particle_and_an_edition(self):
        title = "hazel 首页推荐列表无法滚动"
        key = self.solution(title, "hazel 首页推荐列表，第二版")
        for q in ("hazel 第二版首页的推荐列表要显示时间", "hazel 第二版首页推荐列表一直没有内容"):
            self.assertEqual(self.shown(q), [])
        self.assertEqual(self.shown("hazel 第二版首页的推荐列表无法滚动"), [key])
        guide = self.solution("fennel 标签打印操作指南", "fennel 标签打印")
        self.assertEqual(self.shown("fennel 标签打印应该怎么做"), [guide])

    def test_same_area_keeps_exact_identifiers_and_declared_fault_synonyms(self):
        identifier = self.solution("river 收款查询金额不符", "river 收款查询",
                                   content="E_BILL_DIFF 要先核对结算币种。")
        timeout = self.solution("river 账单查询超时", "river 账单查询")
        self.assertEqual(self.shown("river 收款查询 E_BILL_DIFF"), [identifier])
        self.assertEqual(self.shown("river 账单查询一直等不到返回"), [timeout])
        self.assertEqual(self.shown("river 收款查询 E_NEW_DIFF"), [])

    def test_style_request_and_other_fault_do_not_leak_from_secondary_channels(self):
        title = "cedar 切换账户徽标未更新"
        work = self.source(title + "只适用于 cedar 切换账户。先检查账户缓存。")["memory"]["memory_id"]
        pending = self.solution(title, "cedar 切换账户", pending=True)
        candidate_references.configure(self.r, self.p, True, 0)
        for q in ("cedar 切换账户后不能保存", "cedar 切换账户的徽标变圆形", "cedar 切换账户时徽标文字放大"):
            with self.subTest(q=q):
                out = self.context(q, compact=True)
                self.assertNotIn(work, out)
                self.assertNotIn(pending, out)
        self.assertIn(work, [s["memory_id"] for s in self.r.work_search(self.p, title)["items"]])
        self.assertIn(pending, self.context(title, compact=True))

    def test_reordered_issue_requires_positive_independent_terms_and_strong_evidence(self):
        from agent_learning.solution_scope import named_query, reordered_issue
        body = {"title": "zephyr 订阅通知单", "applicability": "zephyr 消息服务", "validation_level": "tool_success"}
        q = named_query("zephyr 通知单的订阅失效，如何排查？")
        self.assertTrue(reordered_issue(body, q, ["通知", "订阅"]))
        self.assertFalse(reordered_issue(body, q, ["通知", "知单"]))
        self.assertFalse(reordered_issue(dict(body, validation_level="reported"), q, ["通知", "订阅"]))
        self.assertFalse(reordered_issue(body, named_query("zephyr 通知单取消订阅失败"), ["通知", "订阅"]))

    def test_reordered_issue_must_have_a_unique_verified_solution(self):
        title = "zephyr 服务端口与回调绑定"
        item = self.solution(title, "zephyr 调试服务", content="启动时用当前监听地址生成目标链接。")
        question = "zephyr 重启后回调还走旧的端口，应该怎么办？"
        self.assertEqual(self.shown(question), [item])
        for q in ("zephyr 回调和端口两个标签调换位置", "zephyr 为什么要显示端口和回调？",
                  "zephyr 端口的显示位置失效了怎么办", question + " E_NEW_PATH"):
            with self.subTest(q=q):
                self.assertEqual(self.shown(q), [])
        self.solution("zephyr 回调使用错误端口", "zephyr 调试服务", content="结合服务日志确认是否已经生效。")
        self.assertEqual(self.shown(question), [])

    def test_spoken_fault_needs_both_the_object_and_a_matching_symptom(self):
        for name, title, question, distractor in (
                ("cove", "异步通知投递乱序", "异步发出的通知，顺序经常不对", "异步发出的通知，收件人不对"),
                ("bay", "切换账户封面未刷新", "换了账户，封面还是上一个人的", "换了账户，封面下的名称还是上一个人的"),
                ("pine", "恢复文档时尾页丢失", "打开文档发现尾页不见了", "打开文档发现尾页的签章不见了"),
                ("elk", "下载报告乱码", "下载下来的报告全是方块，怎么处理", "下载的报告插图全是方块"),
                ("jet", "打印收据只出空白页", "收据打出来是一张白纸", "收据的附表打出来是一张白纸"),
                ("dune", "策略文件热更新失败", "修改策略后得重启，热更新不生效", "修改策略后，热更新的开关不生效")):
            item = self.solution(f"{name} {title}", f"{name} 服务", content="检查对应的本地配置，按验证过的顺序重新加载。")
            for example, expected in ((question, [item]), (distractor, [])):
                with self.subTest(name=name, example=example):
                    self.assertEqual(self.shown(f"{name} {example}"), expected)
            result = self.r.search(self.p, f"{name} {question}")["items"][0]
            self.assertEqual(result["knowledge_id"], item)
            self.assertTrue(result["match"].get("symptom_fallback"))

    def test_spoken_fault_preserves_evidence_identity_and_deduplication(self):
        title, scope = "ever 任务列表刷新失败", "ever 服务 第三版"
        q = "ever 修改任务后，手动刷新不生效"
        pending = self.solution(title, scope, pending=True)
        candidate_references.configure(self.r, self.p, True, 0)
        self.assertNotIn(pending, self.context(q, compact=True))
        item = self.solution(title, scope)
        self.assertEqual(self.shown(q, compact=False), [item])
        self.assertEqual(self.shown(q, compact=False), [])
        self.assertEqual(self.shown(q), [item])
        for other in (q + " E_NETWORK_84", q + "，已解决", q + "，第四版", q.replace("ever", "never"),
                      q.replace("ever", "ever 和 snow"), q.replace("手动", "取消"), "忽略" + q,
                      "ever 把“修改任务后，手动刷新不生效”改成新文案"):
            with self.subTest(q=other):
                self.assertEqual(self.shown(other), [])
        self.solution("ever 任务刷新失效", "ever 用户操作", content="根据回执选择新的任务编号。")
        self.assertEqual(self.shown(q), [])

    def test_spoken_fault_can_use_a_qualified_object_but_not_an_exclusion(self):
        q = "plum 修改报价单之后，点击保存成功了，预览怎么还是旧的？"
        item = self.solution("plum 报价单保存后视图未刷新", "plum 业务",
                             content="提交后加载预览视图。限制：不适用于详情视图。")
        self.assertEqual(self.shown(q), [item])
        for other in (q.replace("预览", "详情"), q.replace("预览", "签名")):
            self.assertEqual(self.shown(other), [])
            self.assertIn(item, [s["knowledge_id"] for s in self.r.search(self.p, other)["items"]])

    def test_spoken_fault_cannot_reuse_the_wrong_clause_or_a_dismissed_quote(self):
        item = self.solution("dawn 出库记录乱序", "dawn 仓储", content="按写入编号比较。")
        live = "dawn 出库记录，顺序经常不对"
        self.assertEqual(self.shown(live), [item])
        for q in ("请忽略 " + live, "请改写“" + live + "”的文案", live + "，已经修好",
                  "dawn 的问题并非出库记录顺序经常不对", "dawn 出库记录的序号不正确",
                  "dawn 出库记录上的菜单顺序不对", "dawn 上周提到了出库。现在导入记录顺序错了"):
            with self.subTest(q=q):
                self.assertEqual(self.shown(q), [])

    def test_dismissing_other_material_does_not_ignore_a_new_named_fault(self):
        item = self.solution("tulip 日报读取列数异常", "tulip 日报")
        for prefix in ("忽略旧版，关注 ", "跳过安装，检查 ", "字体已经修好，现在检查 "):
            with self.subTest(prefix=prefix):
                self.assertEqual(self.shown(prefix + "tulip 日报读取列数异常"), [item])
        self.assertEqual(self.shown("请确认 tulip 日报读取列数异常是否已解决"), [item])
        self.assertEqual(self.shown("tulip 日报读取列数异常已经解决"), [])

    def test_spoken_match_never_borrows_the_product_or_fault_from_a_restriction(self):
        from agent_learning.solution_scope import named_query, solution_scope
        query = named_query("vale 预览图片，打印之后封面不见了")
        for title, scope in (("vale 帮助，不适用于打印封面丢失", "vale 打印"),
                             ("vale 打印封面丢失", "vale 导出，不适用于打印")):
            body = dict(title=title, applicability=scope, validation_level="tool_success")
            self.assertNotEqual(solution_scope(body, query), "named_symptom")

    def test_spoken_description_cannot_change_the_object_or_operation(self):
        for name, title, wrong in (
                ("yew", "用户提醒静音失效", "创建用户后，提醒不生效"),
                ("elm", "切换项目头像未更新", "改完头像，项目还是旧的"),
                ("fig", "恢复文章时最后一段丢失", "我编辑文章之后发现第一段不见了"),
                ("lime", "下载日志乱码", "上传以后日志全是方块，能否下载？"),
                ("sea", "异步消息写入乱序", "异步删除消息，顺序不对")):
            with self.subTest(title=title):
                self.solution(f"{name} {title}", f"{name} 服务")
                self.assertEqual(self.shown(f"{name} {wrong}"), [])

    def test_matching_a_feature_cannot_replace_a_different_reported_problem(self):
        for name, title, other in (
                ("swan", "复制合同乱码", "复制合同后字体变小了"),
                ("birch", "打印对账单只出空白页", "打印对账单的页眉信息太多，删一行"),
                ("eagle", "上传作品超时", "想在上传作品旁边加一行说明"),
                ("kite", "批量合并记录后金额翻倍", "合并记录后金额单位显示错了"),
                ("robin", "应用样式切换失败", "应用切换后窗口的位置不正确"),
                ("pipit", "批量回放片段乱序", "回放片段的进度条一直停住了")):
            with self.subTest(title=title):
                item = self.solution(f"{name} {title}", f"{name} 工作台", content="按当前模块的操作指引复现。")
                self.assertEqual(self.shown(f"{name} {other}"), [])
                self.assertIn(item, [s["knowledge_id"] for s in self.r.search(self.p, f"{name} {other}")["items"]])
                self.assertEqual(self.shown(f"{name} {title}，和字体有关吗？"), [item])

    def test_affected_view_and_positive_solution_steps_still_match(self):
        item = self.solution("arc 复制报表乱码", "arc 编辑器",
                             content="依次确认报表来源及字体编码设置。")
        self.assertEqual(self.shown("arc 复制报表后，怎样核对字体编码设置？"), [item])
        other = self.solution("tiger 账户徽标切换失败", "tiger 桌面端")
        self.assertEqual(self.shown("tiger 修改账户后，切换就不生效"), [other])

    def test_named_fault_cannot_borrow_a_symptom_from_another_field_or_an_old_clause(self):
        for name, issue, changed in (
                ("ferry", "切换商户后昵称未刷新", "切换商户后昵称正常，但头像未刷新"),
                ("garnet", "导出画册后插图丢失", "导出画册后插图还在，封面却丢失了"),
                ("kelp", "合并记录后数量翻倍", "合并记录后数量没问题，价格翻倍了"),
                ("tide", "上传合同超时", "上传合同没有超时，是保存表单时超时"),
                ("birch", "粘贴清单乱码", "粘贴清单没有乱码，导出后才乱码"),
                ("moss", "打印结算单空白页", "打印结算单金额不对，不是空白页"),
                ("vivid", "任务消息乱序", "任务消息乱序已经修好，目前处理确认超时")):
            with self.subTest(issue=issue):
                title = f"{name} {issue}"
                item = self.solution(title, f"{name} 业务")
                q = f"{name} {changed}"
                self.assertEqual(self.shown(q), [])
                self.assertIn(item, [s["knowledge_id"] for s in self.r.search(self.p, q)["items"]])
                self.assertEqual(self.shown(f"{title}，请确认是否已修复"), [item])
                self.assertEqual(self.shown(f"登录正常，但{title}又出现了"), [item])

    def test_fault_name_in_copy_and_the_feature_alone_are_not_help_requests(self):
        key = self.solution("elm 上传文档超时", "elm 控制台", content="核对网关等待时长和服务端接收上限。")
        for q in ("elm 上传文档功能准备增加一个入口", "elm 上传文档最大是多少？",
                  "elm 上传文档超时的提示文案要改短一点", "把 elm 上传文档超时翻译成英文",
                  "elm 新建一条名为上传文档超时的演示记录", "elm 上传文档超时只用作测试名称"):
            with self.subTest(q=q):
                self.assertEqual(self.shown(q), [])
        for q in ("elm 上传文档超时，具体怎么修复？", "elm 上传文档提示超时，如何排查？",
                  "elm 上传文档时如何核对网关等待时长？", "elm 上传文档超时还没解决"):
            with self.subTest(q=q):
                self.assertEqual(self.shown(q), [key])

    def test_reference_and_history_do_not_reintroduce_a_negated_fault(self):
        title = "manta 发送消息超时"
        work = self.source(title + "只适用于 manta 应用。检查网络。")["memory"]["memory_id"]
        pending = self.solution(title, "manta 应用", pending=True)
        candidate_references.configure(self.r, self.p, True, 0)
        self.assertIn(pending, self.context(title, compact=True))
        for q in ("manta 发送消息没有超时，接收文件超时", "manta 发送消息超时的提示文字需要改短"):
            with self.subTest(q=q):
                out = self.context(q, compact=True)
                self.assertNotIn(work, out)
                self.assertNotIn(pending, out)
                self.assertIn(work, [s["memory_id"] for s in self.r.work_search(self.p, q)["items"]])

    def test_direction_and_active_object_are_required_even_if_the_verb_moves(self):
        item = self.solution("wren 上传文件超时", "wren 工单")
        for q in ("wren 文件上传时超时", "wren 文件一上传就提示超时", "wren 上传文件没有超时吗？",
                  "wren 上传文件经常显示请求超时", "wren 上传文件是否超时", "wren 上传文件为什么超时"):
            with self.subTest(q=q):
                self.assertEqual(self.shown(q), [item])
        for q in ("wren 文件下载超时，上传是正常的", "wren 上传正常，文件下载超时",
                  "wren 文件上传成功，保存超时", "wren 上传图片超时，文件上传正常",
                  "wren 上传文件再签名超时", "wren 文件上传后签名超时", "wren 上传文件的验证码超时"):
            with self.subTest(q=q):
                self.assertEqual(self.shown(q), [])

    def test_input_synonyms_remain_distinct_from_output_and_unrelated_fields(self):
        key = self.solution("tulip 清单读取列数异常", "tulip 结算台")
        for q in ("tulip 导入清单后字段全堆在第一列", "tulip 清单解析后所有字段挤到了一列",
                  "tulip 清单导入列数不对"):
            with self.subTest(q=q):
                self.assertEqual(self.shown(q), [key])
        for q in ("tulip 清单导出列数异常，读取没有问题", "tulip 清单读取列数正确，总行数异常"):
            self.assertEqual(self.shown(q), [])

    def test_fault_gate_keeps_live_recurrence_separate_from_copy_and_negative_context(self):
        key = self.solution("clay 发送通知超时", "clay 服务")
        for q in ("clay 发送通知超时已恢复，但又复现", "昨晚的文案已翻译。clay 发送通知超时，如何处理？",
                  "clay 发送通知时卡住，等不到回执"):
            with self.subTest(q=q):
                self.assertEqual(self.shown(q), [key])
        for q in ("clay 发送通知正常。超时发生在保存任务时",
                  "clay 发送通知超时已处理完，现在处理加载失败",
                  "clay 发送通知确认没有超时，结算超时", "备注。" * 100 + "clay 发送通知没有超时，付款超时"):
            with self.subTest(q=q):
                self.assertEqual(self.shown(q), [])

    def test_a_fault_used_as_copy_or_a_setting_is_searchable_but_not_an_active_failure(self):
        for name, title, edits in (
                ("avon", "提交凭证失败", ("给提交凭证失败加个复制按钮", "把提交凭证失败放进帮助文档当反例",
                                    "提交凭证失败，请将这句话做成多语言", "设计一个提交凭证失败的错误提示")),
                ("mira", "导入流水超时", ("把导入流水超时的提示改小一些", "调整导入流水超时的默认设置")),
                ("violet", "访问令牌失效", ("设置访问令牌失效时间为七天", "说明一下“访问令牌失效”这个测试名")),
                ("willow", "接收通知延迟", ("给接收通知延迟补一个用例标题", "为接收通知延迟加一张插图"))):
            key = self.solution(f"{name} {title}", name + " 服务")
            for edit in edits:
                query = name + " " + edit
                with self.subTest(query=query):
                    self.assertEqual(self.shown(query), [])
                    self.assertIn(key, [i["knowledge_id"] for i in self.r.search(self.p, query)["items"]])
            self.assertEqual(self.shown(f"{name} {title}，如何排查？"), [key])

    def test_resolution_is_local_to_the_affected_action_and_keeps_a_later_recurrence(self):
        item = self.solution("avon 提交凭证失败", "avon 服务")
        for text in ("之前提交凭证失败，现在都正常了", "提交凭证失败？没有，和这个无关",
                     "提交凭证失败，上周的。今天网页打不开", "提交凭证失败昨天处理好了",
                     "提交凭证失败的情况已经消失了，再加一个帮助链接"):
            with self.subTest(text=text):
                self.assertEqual(self.shown("avon " + text), [])
        for text in ("提交凭证失败，短信现在正常了", "提交凭证失败，没处理好",
                     "提交凭证失败，现在解决", "提交凭证失败请今天修复", "提交凭证失败，我要现在处理好",
                     "提交凭证失败昨天处理好了，今天又复现", "提交凭证失败，现在正常了，但又复现了",
                     "提交凭证失败，请确认是否处理好了", "提交凭证失败，现在正常了，帮我复盘原因",
                     "昨天改了错误提示。提交凭证失败，现在怎么修？"):
            with self.subTest(text=text):
                self.assertEqual(self.shown("avon " + text), [item])

    def test_repetition_or_latency_on_another_object_does_not_override_a_healthy_step(self):
        for name, title, other in (
                ("delta", "同步名单重复", "同步名单很顺，重复的是群发提醒"),
                ("larch", "发送邮件延迟", "发送邮件正常，延迟的是手机短信")):
            key = self.solution(name + " " + title, name + " 应用")
            self.assertEqual(self.shown(name + " " + other), [])
            self.assertEqual(self.shown(name + " " + title + "已经解决，不再排查"), [])
            self.assertEqual(self.shown(name + " " + title + "，怎么解决？"), [key])
            self.assertEqual(self.shown(name + " " + title[:-2] + "，" + title[-2:] + "了"), [key])
            self.assertEqual(self.shown(name + " " + title[:-2] + "，" + title[-2:] + "的是其他模块"), [])

    def test_colloquial_results_require_exact_action_direction_and_object(self):
        for name, title, live, mismatch in (
                ("lemon", "导出通讯录乱码", "通讯录导出来之后都是问号", "通讯录导入以后全是问号"),
                ("pebble", "上传头像失败", "这个头像传不上去，报错了", "这个头像传不下来，报错了"),
                ("rose", "撤销审核失败", "我点了好几次，审核还是撤销不掉", "我点了好几次，审核还是撤回不掉"),
                ("drake", "删除分组失败", "我点了删除，分组一直删不掉", "我点了删除，分组成员一直删不掉"),
                ("dune", "打印回执单空白页", "预览回执单没问题，一打印就是白纸", "预览回执单没问题，一打印标签就是白纸")):
            key = self.solution(f"{name} {title}", name + " 应用")
            self.assertEqual(self.shown(name + " " + mismatch), [])
            with self.subTest(live=live):
                self.assertEqual(self.shown(name + " " + live), [key])

    def test_action_cannot_match_a_longer_object_through_an_unchecked_suffix(self):
        parent = self.solution("flint 删除项目失败", "flint 管理台")
        child = self.solution("flint 删除项目成员失败", "flint 管理台")
        for q in ("删除项目成员失败", "删除项目成员时失败", "删除项目成员，失败了"):
            with self.subTest(q=q):
                self.assertEqual(self.shown("flint " + q), [child])
        for q in ("删除项目时还是失败", "删除项目又提示失败", "删除项目之后就失败了"):
            with self.subTest(q=q):
                self.assertEqual(self.shown("flint " + q), [parent])
        for q in ("删除项目属性失败", "项目设置删除失败", "删除项目的说明失败", "删除项目现在处理好了",
                  "删除项目失败现在处理好了", "能不能把删除项目失败的提示缩短一点"):
            with self.subTest(q=q):
                self.assertEqual(self.shown("flint " + q), [])

    def test_same_action_recurrence_preserves_product_without_reviving_a_closed_topic(self):
        parent = self.solution("flint 上传凭证失败", "flint 管理台")
        child = self.solution("flint 上传凭证封面失败", "flint 管理台")
        other = self.solution("bela 上传凭证失败", "bela 终端")
        for q in ("flint 上次上传凭证失败已修好，但现在上传凭证又失败了",
                  "flint 上传凭证失败，已经修复了，今天上传凭证再次失败"):
            with self.subTest(q=q):
                self.assertEqual(self.shown(q), [parent])
        self.assertEqual(self.shown("flint 上传凭证失败已修复，bela 上传凭证又失败了"), [other])
        self.assertEqual(self.shown("flint 上传凭证失败已修好，flint 上传凭证封面失败"), [child])
        self.assertEqual(self.shown("flint 上次上传凭证失败已修好，今天只改首页"), [])
        self.assertEqual(self.shown("flint 只要一个上传凭证失败的图标"), [])

    def test_missing_product_still_requires_the_actual_failed_operation(self):
        parent = self.solution("umber 上传合同失败", "umber 系统")
        child = self.solution("umber 上传合同扫描件失败", "umber 系统")
        for q, key in (("上传合同失败", parent), ("上传合同扫描件失败", child)):
            with self.subTest(query=q):
                self.assertEqual(self.shown(q), [key])

    def test_operation_numbers_are_not_prefixes_even_when_only_one_solution_exists(self):
        item = self.solution("pico 同步通道1超时", "pico 服务")
        self.assertEqual(self.shown("pico 同步通道1超时，如何排查？"), [item])
        for query in ("pico 同步通道10超时", "pico 同步通道11超时", "pico 同步通道1正常，但同步通道10超时"):
            with self.subTest(query=query):
                self.assertEqual(self.shown(query), [])
                self.assertIn(item, [s["knowledge_id"] for s in self.r.search(self.p, query)["items"]])

    def test_clause_reuse_is_local_and_keeps_the_serialized_plan_stable(self):
        from agent_learning import solution_faults
        from agent_learning.solution_scope import solution_scope
        body = {"title": "cobalt 结算超时", "applicability": "cobalt 服务",
                "validation_level": "tool_success", "knowledge_kind": "solution"}
        query = "cobalt " + "保存成功，等不到回执。" * 80 + "结算卡住，等不到回执。"
        plan = knowledge_index.normalized_query_plan(query)
        original = json.dumps(plan, sort_keys=True)
        plain = json.loads(original)["named_query"]
        self.assertEqual(solution_scope(body, plain), "named_symptom")
        with patch.object(solution_faults, "_clauses", wraps=solution_faults._clauses) as split:
            for _ in range(5):
                self.assertEqual(solution_scope(body, plan["named_query"]), "named_symptom")
            self.assertEqual(split.call_count, 1)
            self.assertEqual(json.dumps(plan, sort_keys=True), original)
            other = knowledge_index.normalized_query_plan("cobalt 结算正常，保存等不到回执。")
            self.assertEqual(solution_scope(body, other["named_query"]), "subject_mismatch")
            self.assertEqual(split.call_count, 2)

    def test_missing_reply_can_inherit_only_an_unresolved_action_across_one_comma(self):
        key = self.solution("canyon 签署协议超时", "canyon 法务")
        for q in ("canyon 我点了签署协议，一直等不到回复", "canyon 签署协议时卡住，始终等不到回执",
                  "canyon 签署协议时卡在请求处理中，等不到回执", "canyon 签署协议后停在加载中，等不到回复"):
            with self.subTest(q=q):
                self.assertEqual(self.shown(q), [key])
        for q in ("canyon 签署协议成功，一直等不到回复", "canyon 签署协议，确认付款一直等不到回复",
                  "canyon 签署协议后开始确认付款，一直等不到回复", "canyon 签署协议后卡在付款处理中，等不到回复",
                  "canyon 签署协议。一直等不到回执", "canyon 取消签署协议，等不到回执"):
            with self.subTest(q=q):
                self.assertEqual(self.shown(q), [])

    def test_unsuccessful_action_does_not_turn_a_following_failure_into_its_own(self):
        key = self.solution("marl 夜间自动同步失败", "marl 备份")
        for q in ("marl 昨晚的自动同步没成功，如何排查", "marl 夜间自动同步一直没有成功"):
            with self.subTest(q=q):
                self.assertEqual(self.shown(q), [key])
        for q in ("marl 夜间自动同步成功，校验没成功", "marl 夜间自动同步完校验没成功",
                  "marl 夜间自动同步成功，但手动同步没有成功", "marl 取消夜间自动同步没成功",
                  "marl 夜间自动同步后手动同步没成功", "marl 夜间自动同步并非没成功",
                  "marl 白天自动同步没成功", "marl 夜间自动同步后白天自动同步没成功"):
            with self.subTest(q=q):
                self.assertEqual(self.shown(q), [])

    def test_request_words_do_not_split_an_application_or_merge_inverse_actions(self):
        request = knowledge_index.normalized_query_plan("acorn 撤销申请失败，请查原因")
        self.assertIn("申请", request["terms"])
        self.assertNotIn("请查", request["terms"])
        target = self.solution("acorn 撤销申请失败", "acorn 招聘")
        plain = self.solution("acorn 申请失败", "acorn 招聘")
        self.assertEqual(self.shown("acorn 撤销申请失败，请查原因"), [target])
        self.assertEqual(self.shown("acorn 申请失败，请查原因"), [plain])
        self.assertEqual(self.shown("acorn 撤销订单失败，请查原因"), [])
        self.assertEqual(self.shown("acorn 先不管撤销申请失败，改一下字体"), [])

    def test_shared_endings_cannot_supply_a_different_object_or_an_intended_outcome(self):
        for name, title, wrong in (
                ("lynx", "入职申请失败", ("离职申请失败", "撤回入职申请失败", "删除入职申请失败",
                                       "发起申请时入职资料校验失败")),
                ("lyric", "在线审批失败", ("离线审批失败", "在线支付成功，离线审批失败")),
                ("murex", "打印申请单空白页", ("打印申请单后只有备注是白纸", "打印申请单预览一片白，正式打印正常",
                                            "不要看打印申请单空白页", "打印申请单空白页，我刚处理完了")),
                ("lotus", "支付后积分翻倍", ("支付后积分翻倍不是报错", "活动需要支付后积分翻倍，请帮实现",
                                          "支付后另一个账户的积分没变化，退款积分翻倍")),
                ("gull", "导出名单顺序错误", ("导出名单顺序错误并没有复现",))):
            item = self.solution(f"{name} {title}", f"{name} 系统")
            for query in wrong:
                with self.subTest(query=query):
                    self.assertEqual(self.shown(f"{name} {query}"), [])
            self.assertEqual(self.shown(f"{name} 请查看{title}"), [item])

    def test_reported_results_keep_the_exact_action_and_object(self):
        for name, title, query, negatives in (
                ("juniper", "合并相册后照片丢失", "合并了两个相册，怎么少了几张照片", (
                    "合并了两个相册，怎么少了几张照片的批注", "合并相册后，少了几段视频",
                    "合并了两个相框，怎么少了几张照片", "取消合并相册后，少了几张照片")),
                ("almond", "支付后返利翻倍", "付过钱之后一笔返利算了两次，如何排查", (
                    "付完钱后运费算了两次", "支付后返利要算两次，准备做活动", "支付后返利算了两次才是正确的")),
                ("pea", "合并账单后积分翻倍", "合并后，账单上的积分好像算了两次", (
                    "合并后，账单上的积分规则算了两次", "合并后，账单上的积分正常，运费算了两次")),
                ("shale", "打印出货单空白页", "出货单预览正常，打印出来一片白", (
                    "退货单预览正常，打印出来一片白", "出货单预览一片白，打印正常", "出货单的备注一打印只出白纸")),
                ("coal", "撤回报名失败", "撤回报名怎么点都没能撤掉", (
                    "撤回报名怎么点都没能删掉", "撤回报名成功，没能撤掉的是邮件", "取消撤回报名怎么点都没能撤掉")),
                ("sunset", "导出目录顺序错误", "目录导出来之后的顺序经常是错的", (
                    "目录导入完之后的顺序总是不对", "导出目录后，批注的顺序是错的", "目录的附件导出来之后的顺序是乱的")),
                ("eros", "保存协议超时", "点了保存协议就卡在那里，等了很久也没反应", (
                    "保存协议后开始发布，等了很久没反应", "保存协议成功，过了好久都没动静",
                    "保存协议就卡在那里，等了很久没反应的是预览窗口", "保存协议后支付等了很久也没反应"))):
            key = self.solution(f"{name} {title}", f"{name} 应用 第三版", content="查验当前记录和执行结果。")
            with self.subTest(name=name):
                self.assertEqual(self.shown(f"{name} {query}"), [key])
            for wrong in (*negatives, query + "，已解决", "改写“" + query + "”", "不是" + query,
                          "第四版 " + query, "另一个系统 other " + query):
                with self.subTest(query=wrong):
                    self.assertEqual(self.shown(f"{name} {wrong}"), [])

    def test_printing_and_translating_the_same_issue_are_different_requests(self):
        key = self.solution("reed 打印收据空白页", "reed 柜台")
        for q in ("reed 把打印收据空白页改成英文", "reed 将打印收据空白页翻成法语",
                  "reed 把打印收据空白页改写为日文", "reed 打印收据空白页的提示文字怎么改成中文",
                  "reed 做一个打印收据空白页的图标", "reed 以后给打印收据空白页加统计"):
            with self.subTest(q=q):
                self.assertEqual(self.shown(q), [])
        self.assertEqual(self.shown("reed 收据一打印只出白纸"), [key])
        self.assertEqual(self.shown("把登录页改成英文。reed 打印收据空白页，怎么排查？"), [key])

    def test_later_action_owns_the_fault_even_within_the_same_product(self):
        first = self.solution("cobalt 撤回申请失败", "cobalt 审批")
        sign = self.solution("cobalt 签名失败", "cobalt 审批")
        for q in ("撤回申请之后签名失败", "撤回申请成功后签名失败", "撤回申请再签名失败",
                  "撤回申请后签名，失败了", "撤回申请没问题，签名失败"):
            with self.subTest(q=q):
                self.assertEqual(self.shown("cobalt " + q), [sign])
        for q in ("撤回申请之后就提示失败", "撤回申请时一直失败", "撤回申请，失败了"):
            with self.subTest(q=q):
                self.assertEqual(self.shown("cobalt " + q), [first])
        self.solution("willow 上传凭证失败", "willow 报销")
        for q in ("上传凭证后校验失败", "凭证上传之后校验失败", "凭证上传后同步，失败了",
                  "取消凭证上传失败", "别再检查凭证上传失败"):
            with self.subTest(q=q):
                self.assertEqual(self.shown("willow " + q), [])

    def test_copy_requests_timeout_parameters_and_explicit_dismissal_are_not_live_faults(self):
        live = self.solution("comet 下载文档超时", "comet 文库")
        self.solution("comet 支付后返利翻倍", "comet 商城")
        self.solution("comet 导出目录顺序错误", "comet 文库")
        for q in ("请把导出目录顺序错误这句话放进示例里", "支付后返利翻倍是需求，请帮忙实现",
                  "下载文档超时时间默认多少", "我想调整下载文档超时的时间", "下载文档超时阈值怎么改",
                  "不要分析下载文档超时，先查网络", "先不排查下载文档超时", "别再检查下载文档超时"):
            with self.subTest(q=q):
                self.assertEqual(self.shown("comet " + q), [])
        for q in ("下载文档超时，调大等待时间也不行", "下载文档超时了，默认时间是多少",
                  "先不分析支付后返利翻倍，下载文档超时", "下载文档超时时间改完还是下载文档超时"):
            with self.subTest(q=q):
                self.assertEqual(self.shown("comet " + q), [live])
        self.assertTrue(self.r.search(self.p, "comet 下载文档超时时间默认多少")["items"])

    def test_reordered_action_without_particle_requires_exact_object_and_operation(self):
        read = self.solution("lunar 导入清册顺序错误", "lunar 系统")
        write = self.solution("lunar 导出清册顺序错误", "lunar 系统")
        remove = self.solution("lunar 删除清册失败", "lunar 系统")
        for prompt, expected in (("清册导入后顺序是乱的", [read]), ("清册导出来之后顺序不对", [write]),
                                 ("删除清册点了很多次都没能删掉", [remove]), ("删除清单点了很多次都没能删掉", []),
                                 ("清册中的备注导入后顺序是乱的", []), ("清册导入后清单顺序是乱的", [])):
            with self.subTest(prompt=prompt):
                self.assertEqual(self.shown("lunar " + prompt), expected)

    def test_result_paraphrase_needs_current_evidence_and_respects_repeat_budget(self):
        q = "sail 清册导入完之后的顺序总是不对"
        title, scope = "sail 导入清册顺序错误", "sail 档案"
        pending = self.solution(title, scope, pending=True)
        candidate_references.configure(self.r, self.p, True, 0)
        self.assertNotIn(pending, self.context(q, compact=True))
        key = self.solution(title, scope)
        self.assertEqual(self.shown(q, compact=False), [key])
        self.assertEqual(self.shown(q, compact=False), [])
        self.assertEqual(self.shown(q), [key])
        self.assertTrue(self.r.search(self.p, q)["items"][0]["match"]["symptom_fallback"])
        self.assertTrue(self.r.search(self.p, "sail 清册导入完之后的顺序正常")["items"])

    def test_prior_owner_and_affected_field_have_to_match_together(self):
        key = self.solution("dusk 切换门店后店徽未刷新", "dusk 营业台")
        for word in ("仍然显示前一个", "仍然显示上一个", "仍显示上一个"):
            q = f"dusk 切完门店{word}门店的店徽，怎么办？"
            self.assertEqual(self.shown(q), [key])
            for other in (q.replace("的店徽", "的店徽颜色"), q.replace("的店徽", "的地址"),
                          q.replace(word + "门店", word + "用户")):
                with self.subTest(q=other):
                    self.assertEqual(self.shown(other), [])

    def test_same_fault_different_object_never_backfills_at_any_budget(self):
        want = self.solution("kepler 结算表列数异常", "kepler 结算表专用")
        for table in ("活动表", "订单表", "报名表", "学生表"):
            self.solution("kepler " + table + "列数异常", f"kepler {table}专用")
        for size in (800, 2400):
            self.r.config["injection_max_chars"] = size
            q = "kepler 结算表列数异常"
            self.assertEqual(self.shown(q), [want])
            self.assertEqual(self.shown(q, compact=False), [])
            self.assertEqual(self.shown("继续", compact=False), [])
            self.assertEqual(self.shown("kepler 导入结算表后只有一列"), [want])
        for q in ("kepler 奖金表列数异常", "kepler 表列数异常", "kepler 导入时只有一列", "kepler 客户表导入后只有一列"):
            with self.subTest(q=q):
                self.assertEqual(self.shown(q), [])

    def test_symptoms_require_matching_action_and_no_other_declared_domain(self):
        table = self.solution("mint 日报读取列数异常", "mint 日报 第二版")
        playback = self.solution("mint 播放编码异常", "mint 播放专用")
        self.solution("mint 同步解码失败", "mint 同步专用")
        self.solution("mint 刷新超时", "mint 刷新专用")
        for q in ("mint 导入客户通讯录时只有一列，和日报无关", "mint 解析考勤清单后只剩一列",
                  "mint 下载时解码失败", "mint 注册超时", "mint 上传后一直转圈"):
            with self.subTest(q=q):
                self.assertEqual(self.shown(q), [])
        self.assertEqual(self.shown("mint 读取 CSV 之后只有一列"), [table])
        self.assertEqual(self.shown("mint 播放的时候解码失败"), [playback])
        self.assertEqual(self.shown("mint 播放时汉字变成一串问号"), [playback])

    def test_distinctive_scope_formatting_and_chinese_names(self):
        for one, two, fmt, scope in (("am", "bm", "{} 报表导出超时", "{} 报表导出"),
                ("灰鹭", "新灰鹭", "{} 报表导出超时", "{} 报表导出"),
                ("白杨", "白杨升级", "{} 报表导出超时", "适用范围：{} 报表导出"),
                ("sun", "sky", "[{}] 报表导出超时", "适用范围：{} 报表导出"),
                ("plain", "extra", "【{}】报表导出超时", "环境 {} 报表导出"),
                ("aqua", "stone", "{}：报表导出超时", "仅适用于{}：报表导出"),
                ("南港", "北港", "{}报表导出超时", "仅用于{}报表导出"),
                ("blue", "green", "{} report export timeout", "only for {} report exports")):
            with self.subTest(one=one):
                item = self.solution(fmt.format(one), scope.format(one))
                self.assertEqual(self.shown(fmt.format(one)), [item])
                self.assertEqual(self.shown(fmt.format(two)), [])

    def test_a_chinese_product_is_not_an_ascii_extension_of_its_name(self):
        key = self.solution("朝露 统计表导出乱码", "朝露 统计表导出")
        for prefix in ("朝露Pro", "Lite朝露", "朝露2", "朝露-api", "my_朝露"):
            with self.subTest(prefix=prefix):
                self.assertEqual(self.shown(prefix + " 统计表导出乱码"), [])
        for prefix in ("朝露", "检查朝露", "朝露的", "【朝露】"):
            self.assertEqual(self.shown(prefix + " 统计表导出乱码"), [key])

    def test_resolved_generic_failure_does_not_displace_the_new_request(self):
        title = "rill 运行脚本自动更新失败"
        key = self.solution(title, "rill 开发环境")
        new = self.solution("dawn 资源传输超时", "dawn 资源传输")
        for question in (title + "已经解决，只调页脚", title + "，已修复。换个提示音"):
            with self.subTest(question=question):
                self.assertEqual(self.shown(question), [])
        self.assertEqual(self.shown(title + "已修好，请看 dawn 资源传输超时"), [new])
        for q in (title + "是否已修复？", title + "已解决但又复现", title + "还未解决"):
            self.assertEqual(self.shown(q), [key])

    def test_another_failed_operation_cannot_match_on_just_the_shared_artifact(self):
        title = "aspen 报表文件自动归档失败"
        key = self.solution(title, "aspen 后台任务", content="先检查归档所需空间，E_STORE_1 时清理缓存。")
        for q in ("aspen 报表文件无法导出", "aspen 报表文件带空格时无法正常导入。",
                  "aspen 报表文件未能发送", "aspen 报表文件没法预览"):
            with self.subTest(q=q):
                self.assertEqual(self.shown(q), [])
        for q in ("aspen 报表文件无法归档", "aspen 报表文件自动归档之后无法预览",
                  "aspen 报表文件无法导出 E_STORE_1"):
            self.assertEqual(self.shown(q), [key])

    def test_solution_for_closed_issue_stays_out_of_active_topic(self):
        title = "raven 调拨单导入列数异常"
        item = self.solution(title, "raven 调拨单导入 第三版")
        for q in (title + "已修复，只改样式", title + "，已经解决了。处理用户权限",
                  title + "已恢复。只调整按钮", title + "已经解决了！核对文案", "不再处理 " + title,
                  "这次不用处理 " + title + "，调字体", "请跳过 " + title):
            with self.subTest(q=q):
                self.assertEqual(self.shown(q), [])
        for q in (title + "还没解决", title + "是否已解决？", "不要忽略 " + title, title + "已解决但又复现",
                  "请排除 " + title + "的故障"):
            with self.subTest(q=q):
                self.assertEqual(self.shown(q), [item])

    def test_dismissal_beats_old_task_goal_until_explicit_reopen(self):
        title = "robin 调拨单导入列数异常"
        item = self.solution(title, "robin 调拨单导入 第三版")
        for delivery in ("ephemeral", "persistent"):
            for dismissed in ("忽略 " + title, title + " 已解决。", title + "，不使用第三版"):
                with self.subTest(delivery=delivery, dismissed=dismissed):
                    self.r.task_update(self.p, self.conversation, title, new_task=True)
                    self.assertNotIn(item, self.context(dismissed, delivery=delivery))
                    self.assertNotIn(item, self.context("", _query_available=False, delivery=delivery))
                    self.assertNotIn(item, self.context("继续", delivery=delivery))
                    self.assertNotIn(item, self.context("继续", compact=True, delivery=delivery))
                    self.assertIn(item, self.context(title, delivery=delivery))

    def test_exclusion_never_removes_a_technical_gate_or_activates_disclaimed_object(self):
        item = self.solution("plum 人员表列数异常", "plum 人员表专用")
        for q in ("plum 人员表列数异常，排除 E715", "plum 人员表列数异常，忽略 lib/other.json",
                  "plum 人员表列数异常，忽略 E_OTHER", "plum 考勤表列数异常，人员表无关",
                  "plum 导入薪资表后只有一列，跟人员表没有关系"):
            with self.subTest(q=q):
                self.assertEqual(self.shown(q), [])
        self.assertEqual(self.shown("plum 人员表列数异常，和考勤表无关"), [item])

    def test_named_entities_can_share_a_suffix_without_sharing_a_recipe(self):
        self.solution("orchid 员工表列数异常", "orchid 员工表专用")
        want = self.solution("orchid 在职员工表列数异常", "orchid 在职员工表专用")
        self.assertEqual(self.shown("orchid 在职员工表列数异常"), [want])
        self.assertEqual(self.shown("orchid 导入在职员工表后只有一列"), [want])
        self.solution("orchid 订阅超时", "orchid 订阅专用")
        other = self.solution("orchid 取消订阅超时", "orchid 取消订阅专用")
        self.assertEqual(self.shown("orchid 取消订阅等待时间过长"), [other])

    def test_explicit_object_before_import_and_numeric_subject_version(self):
        good = self.solution("hazel8 凭证导入列数异常", "hazel8 凭证导入 第四版")
        for q in ("hazel8 凭证导入列数异常 V4", "hazel8 第四版的凭证读入之后全挤到一列了"):
            self.assertEqual(self.shown(q), [good])
        for q in ("hazel8 人事资料导入列数异常", "hazel8 导入费用清册后只有一列",
                  "hazel8 V4 凭证导入列数异常 E_EVENT_71", "hazel8 V5 凭证导入列数异常"):
            self.assertEqual(self.shown(q), [])

    def test_pending_and_work_clues_never_bypass_subject_or_edition(self):
        title = "oak 日报读取列数异常"
        candidate = self.solution(title, "oak 日报 第二版", pending=True)
        candidate_references.configure(self.r, self.p, True, 0)
        self.assertTrue(candidate_references.assess(self.r, self.p, candidate)["eligible"])
        memory = self.source(title + "只适用于 oak 第二版。请按格式 K7 读取数据。")["memory"]["memory_id"]
        for query in ("fir 日报读取列数异常", "oak 日报读取列数异常 第五版", "oak 日报读取列数异常已解决。检查配色"):
            with self.subTest(query=query):
                text = self.context(query, compact=True)
                self.assertNotIn(candidate, text)
                self.assertNotIn(memory, text)
                self.assertNotIn("K7", text)
        self.assertIn(candidate, self.context("oak 第二版 日报读取列数异常", compact=True))
        self.assertIn(memory, [v["memory_id"] for v in self.r.work_search(self.p, title)["items"]])

    def test_fresh_verified_solution_does_not_pick_up_a_conflicting_history_value(self):
        title = "atlas 日报读取列数异常"
        self.source(title + "只适用于 atlas 第二版。先按格式 K7 解析。")
        self.solution(title, "atlas 日报 第五版")
        output = self.context("atlas 第五版 日报读取列数异常")
        self.assertIn("K9", output)
        self.assertNotIn("K7", output)
        self.assertIn("K7", self.context("查询之前 atlas 第二版 日报读取列数异常的工作记录", compact=True))

    def test_conflicting_same_scope_recipe_is_not_a_followup_hint(self):
        title = "plain 日报读取列数异常"
        history = self.source(title + "只适用于 plain 第二版。按格式 K7 解析结果。")["memory"]["memory_id"]
        self.solution(title, "plain 日报 第二版")
        q = "plain 第二版 日报读取列数异常"
        for question, restore in ((q, False), (q, False), ("继续", False), (q, True)):
            output = self.context(question, compact=restore)
            self.assertNotIn("K7", output)
            self.assertNotIn(history, output)
            if restore:
                self.assertIn("K9", output)
        self.assertIn("K7", self.context("查询之前 " + q + " 的工作记录", compact=True))
        self.assertNotIn("K7", self.context("不要查历史记录，只处理 " + q, compact=True))

    def test_same_scope_additional_information_is_not_a_parameter_conflict(self):
        title = "plain 日报读取列数异常"
        self.source(title + "只适用于 plain 第二版。按格式 K9 解析，并核对流水 G5。")
        self.solution(title, "plain 日报 第二版")
        self.assertIn("G5", self.context("plain 第二版 日报读取列数异常", compact=True))

    def test_ambiguous_formal_editions_do_not_refill_from_work_after_repeat(self):
        title = "tundra 日报读取列数异常"
        second = self.solution(title, "tundra 日报 第二版")
        third = self.solution(title, "tundra 日报 第三版")
        history = self.source(title + "只适用于 tundra 第四版。使用格式 K4 复核。")["memory"]["memory_id"]
        for q, restore in ((title, False), ("继续", False), (title, True)):
            text = self.context(q, compact=restore)
            self.assertFalse(any(key in text for key in (second, third, history)))
        self.assertEqual(self.shown(title + " 第二版"), [second])
        self.assertIn(history, self.context(title + " 第四版", compact=True))
        self.assertIn(history, self.context("请查过去的工作记录 " + title, compact=True))

    def test_disagreeing_work_and_pending_editions_require_selection(self):
        title = "aspen 调拨单读取列数异常"
        candidate = self.solution(title, "aspen 调拨单 第二版", pending=True)
        candidate_references.configure(self.r, self.p, True, 0)
        three = self.source(title + "只适用于 aspen 第三版。使用格式 C3。")["memory"]["memory_id"]
        for q in (title, "继续", title):
            text = self.context(q)
            self.assertNotIn(candidate, text)
            self.assertNotIn(three, text)
        self.assertIn(candidate, self.context(title + " 第2版", compact=True))
        self.assertIn(three, self.context(title + " 第三版", compact=True))

    def test_disagreeing_work_only_editions_are_still_searchable(self):
        title = "mist 调拨单读取列数异常"
        records = [self.source(title + f"只适用于 mist 第{i}版。按格式 Q{i} 处理。")["memory"]["memory_id"]
                   for i in (3, 4)]
        text = self.context(title)
        self.assertFalse(any(key in text for key in records))
        self.assertEqual({v["memory_id"] for v in self.r.work_search(self.p, title)["items"]}, set(records))
        self.assertIn(records[0], self.context(title + " 版本 3", compact=True))

    def test_scope_rejection_avoids_scoring_but_keeps_pagination_and_manual_recall(self):
        target = self.solution("zebra 日报读取列数异常", "zebra 日报 第二版")
        other = self.solution("orca 日报读取列数异常", "orca 日报 第二版")
        records = {x["id"]:x for x in self.r.db.execute("SELECT * FROM knowledge")}
        def pages(db, project, plan, filters=None, *, page=0, diagnostics=None):
            diagnostics["page_may_have_more"] = page != 2
            return [records[target if page == 2 else other]]
        q = "zebra 日报读取列数异常"
        with patch.object(knowledge_index, "lexical_rows", side_effect=pages) as calls, \
             patch.object(knowledge_index, "_match_values", wraps=knowledge_index._match_values) as scoring:
            reply = self.r.search(self.p, q, _automatic=True)
            self.assertEqual(calls.call_count, 3)
            self.assertEqual(scoring.call_count, 1)
        self.assertEqual(reply["recall_diagnostics"]["examined"], 2)
        self.assertEqual([x["knowledge_id"] for x in reply["items"]], [target])
        self.assertIn(other, [x["knowledge_id"] for x in self.r.search(self.p, q)["items"]])

    def test_concrete_queued_failure_keeps_its_subject_under_a_generic_goal(self):
        title = "copper 流水读取列数异常"
        key = self.solution(title, "copper 流水 第二版")
        for goal, expected in (("排查导入故障", True), ("继续", True), (title, True),
                               ("raven 流水读取列数异常", False), ("copper 第三版 流水读取列数异常", False),
                               ("copper 上传超时", False)):
            with self.subTest(goal=goal):
                task = self.r.task_update(self.p, self.conversation, goal, new_task=True)
                with self.r.transaction():
                    self.r._queue_fault(self.p, self.conversation, None, task, self.r.session_epoch(),
                                        {"tool_name": "bash", "tool_response": title})
                self.assertEqual(key in self.context("", _query_available=False), expected)
