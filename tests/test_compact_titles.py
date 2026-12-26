import unittest

from agent_learning.compact_titles import compact_title
from agent_learning.runtime import clip


class CompactTitleTests(unittest.TestCase):
    def public(self, heading):
        return {"type": "public_summary", "state": "reported", "title": "公开工作说明：" + heading}

    def test_index_recovers_phase_and_topic_from_original_heading(self):
        item = self.public("**R8 光谱采样方法第十七阶段已完成。** 本轮实现了两个有后续研究价值的成果。")
        original = item.copy()
        self.assertNotIn("第十七阶段", clip(item["title"], 40))
        self.assertEqual(compact_title(item, 50), item["title"])
        self.assertEqual(compact_title(item, 40), "R8 光谱采样方法第十七阶段已完成。 本轮实现了两个有后续研究价值的成果。")
        self.assertEqual(item, original)

    def test_complete_short_conditions_survive_and_long_ones_use_ordinary_clipping(self):
        item = self.public("**R8 安全校验及阈值更新第十七阶段已完成。** 仅限开发区，严禁部署。")
        self.assertIn("第十七阶段已完成。 仅限开发区，严禁部署。", compact_title(item, 40))
        item["title"] += "其余区域必须等待下一次签字，尚未批准。"
        self.assertEqual(compact_title(item, 40), clip(item["title"], 40))
        self.assertIn("尚未批准", compact_title(item, 40))

    def test_long_stage_headings_and_segment_numbers_remain_identifiable(self):
        for heading, topic in (("R8 光谱采样第12阶段已完成。", "R8 光谱采样第12阶段"),
                               ("Phase 17: spectral sampling. ", "Phase 17: spectral sampling.")):
            item = self.public(heading + "Additional observations on measurements and accuracy. [2/3]")
            for limit in (40, 50):
                title = compact_title(item, limit)
                self.assertIn(topic, title)
                self.assertTrue(title.endswith(" [2/3]"))
                self.assertLessEqual(len(title), limit)

    def test_long_subject_and_tight_budget(self):
        item = self.public("R8 " + "高频信号" * 10 + "第十二阶段" + "信道响应特征" * 3)
        for limit in (40, 50):
            title = compact_title(item, limit)
            self.assertTrue(title.startswith("R8 "))
            self.assertIn("第十二阶段", title)
            self.assertLessEqual(len(title), limit)
        for limit in (0, 2, 6):
            self.assertEqual(compact_title(item, limit), clip(item["title"], limit))

    def test_long_retracted_claim_does_not_turn_into_a_success_heading(self):
        for ending in ("结论作废", "结果有误", "未通过", "无效"):
            item = self.public("K8 第十七阶段已完成。" + "记录细节" * 10 + ending)
            for limit, refresh in ((33, True), (40, False), (50, False)):
                self.assertIn(ending, compact_title(item, limit, refresh=refresh))

    def test_no_new_claims_from_other_kinds_partial_previews_or_ambiguous_phases(self):
        base = self.public("R8 光谱采样第十五阶段结果分析。" + "背景说明" * 10)
        for item in (dict(base, type="user_correction"), dict(base, type="file_change"),
                     dict(base, state="source_changed"), self.public("第二阶段和第三阶段" + "历史结果" * 10),
                     dict(self.public("普通标题" * 15), summary="第十五阶段已经发布。"),
                     self.public("Phase 17.2 " + "partial " * 9)):
            self.assertEqual(compact_title(item, 40), clip(item["title"], 40))
