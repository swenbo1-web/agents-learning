"""Conservative automatic-only query and delivery-state relevance rules.

This is a material-selection rule, not an expiry, source-health or permission
decision. Manual recall, concrete topics and independent context notices retain
their existing contracts.
"""
from __future__ import annotations

import re

from .solution_scope import active_solution_focus


_EXCLUSION_SCAN_LIMIT = 65_536
_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})([^\r\n]*)")
_QUOTE = re.compile(r" {0,3}>")
_INDENTED_CODE = re.compile(r"^(?: {4}| {0,3}\t)")
_EN_EXCLUSION_TARGET = (r"(?:(?:old|unrelated|irrelevant|obsolete|historical|archived|previous|prior|sample|"
                        r"example|quoted|copied|pasted|programming|technical|error|reference)[ \t]+){0,6}"
                        r"(?:code(?:[ \t]+blocks?)?|blocks?|examples?|samples?|snippets?|logs?|errors?|"
                        r"quotes?|quotations?|transcripts?|notes?|passages?|excerpts?|material|context)")
_EN_EXCLUDED_BLOCK = re.compile(
    r"(?:^|(?<=[.!?;。！？；]))[ \t]*(?:please[ \t]+)?"
    r"(?:ignore|exclude|disregard|do[ \t]+not[ \t]+(?:use|consider|refer[ \t]+to)|"
    r"don['’]t[ \t]+(?:use|consider|refer[ \t]+to))[ \t]+(?:the[ \t]+)?"
    r"(?:(?:following|below|this|these|old|historical|obsolete|archived|previous|prior|unrelated|irrelevant)[ \t]+"
    + _EN_EXCLUSION_TARGET + r"(?:[ \t]+(?:shown[ \t]+)?below)?|" + _EN_EXCLUSION_TARGET + r"[ \t]+(?:shown[ \t]+)?below)"
    r"[ \t]*[:：][ \t]*$", re.I)
_ZH_EXCLUDED_BLOCK = re.compile(
    r"(?:^|(?<=[.!?;。！？；]))[ \t]*(?:请[ \t]*)?(?:先[ \t]*)?"
    r"(?:忽略|跳过|排除|不要(?:使用|用|参考|考虑|依据)|请勿(?:使用|参考)|不必(?:参考|考虑)|不参考)[ \t]*"
    r"(?:以下|下列|下方的?|下面的?|如下|后面的|这些|这个|旧的?|历史|之前的|上次的|过时的?|无关的?)"
    r"(?:[ \t]*(?:这段|历史|旧的?|旧版|示例|参考|无关的?|过时的?|之前的|原来的|已废弃的?|报错|错误|代码)){0,6}"
    r"[ \t]*(?:日志|错误|报错|示例|样例|代码块?|片段|引文|引用|内容|材料|说明|文档|笔记|记录|案例)[ \t]*[:：][ \t]*$")
_ISSUE_ID = r"E_[a-z0-9][a-z0-9_]{1,79}"
_EXCLUDED_ISSUE = re.compile(
    r"\A[ \t]*(?:(?:please[ \t]+)?(?:ignore|discard|disregard)[ \t]+|(?:请)?(?:忽略|排除|跳过)[ \t]*)"
    r"(?P<old_tick>`?)(?P<old>" + _ISSUE_ID + r")(?P=old_tick)"
    r"(?P<old_topic>[ \t]+and(?:[ \t]+[a-z]{2,24}){1,6})?[ \t]*[.;。；][ \t\r\n]*"
    r"(?P<retained>(?:(?:only[ \t]+(?:investigate|check|diagnose)|focus[ \t]+(?:only[ \t]+)?on)[ \t]+|"
    r"(?:只|仅)(?:排查|分析|检查|关注)[ \t]*)"
    r"(?P<new_tick>`?)(?P<new>" + _ISSUE_ID + r")(?P=new_tick)(?![a-z0-9_./:\\-]))", re.I)
_ISSUE_EXCLUSION_QUALIFIER = re.compile(
    r"\b(?:not|only|must|never|always|version|unless|except|verify|confirm|check|investigate|inspect|test|fix|use|touch)\b",
    re.I)


def _active_issue_focus(query: str) -> str:
    change = _EXCLUDED_ISSUE.match(query)
    if change is None or _ISSUE_EXCLUSION_QUALIFIER.search(change["old_topic"] or ""):
        return query
    retained = query[change.start("retained"):]
    if re.search(r"(?<![a-z0-9_])" + re.escape(change["old"]) + r"(?![a-z0-9_])", retained, re.I):
        return query
    return retained


def automatic_query_focus(query: str) -> str:
    """Exclude explicitly disclaimed material from bounded automatic queries."""
    if not query or len(query) > _EXCLUSION_SCAN_LIMIT:
        return query
    query = _active_issue_focus(query)
    if not any(token in query for token in ("```", "~~~", ">")):
        return active_solution_focus(query)
    lines = query.splitlines(keepends=True)
    output = []
    pending = None
    index = 0
    while index < len(lines):
        line = lines[index].rstrip("\r\n")
        fence = _FENCE.fullmatch(line)
        if fence and not (fence[1][0] == "`" and "`" in fence[2]):
            marker = fence[1]
            end = index + 1
            while end < len(lines):
                closer = _FENCE.fullmatch(lines[end].rstrip("\r\n"))
                if closer and closer[1][0] == marker[0] and len(closer[1]) >= len(marker) and not closer[2].strip():
                    break
                end += 1
            if end == len(lines):
                # There is no safe end boundary for an unterminated block.
                output.extend(lines[index:])
                break
            end += 1
        elif _QUOTE.match(line):
            end = index + 1
            while end < len(lines) and _QUOTE.match(lines[end]):
                end += 1
        else:
            if line.strip():
                disclaimer = (None if _INDENTED_CODE.match(line)
                              else _EN_EXCLUDED_BLOCK.search(line) or _ZH_EXCLUDED_BLOCK.search(line))
                pending = (len(output), disclaimer.start()) if disclaimer else None
            output.append(lines[index])
            index += 1
            continue
        if pending is None:
            output.extend(lines[index:end])
        else:
            position, start = pending
            prefix = output[position][:start].rstrip()
            newline = output[position][len(output[position].rstrip("\r\n")):]
            del output[position:]
            if prefix:
                output.append(prefix + newline)
        pending = None
        index = end
    return "".join(output)


_ZH_ACTIONS = ("推送", "安装", "部署", "提交", "更新", "升级", "测试", "验证", "检查",
               "核对", "修复", "优化", "分析")
_ZH_FILLERS = ("本地", "深度", "详细", "仔细", "认真", "进一步", "继续", "接着", "接下来",
               "当前", "现在", "目前", "这次", "本轮", "做好", "完成", "执行", "进行",
               "帮我", "帮忙", "我们", "这个", "这些", "一下", "一遍", "一轮", "代码",
               "插件", "项目", "流程", "功能", "内容", "所有", "全部", "整体", "重新",
               "并且", "然后", "如何", "怎么", "怎样", "是否", "可以", "需要", "确认",
               "确定", "按此", "方法", "说明", "操作", "查询", "查找", "查看", "看看",
               "先", "再", "请", "吧", "好", "和", "并", "及", "的")
_ZH_GENERIC = re.compile("|".join(re.escape(word) for word in sorted(
    set(_ZH_ACTIONS + _ZH_FILLERS), key=lambda word: (-len(word), word))))
_EN_ACTIONS = (r"push(?:ed|ing)?|install(?:ed|ing|ation)?|deploy(?:ed|ing|ment)?|commit(?:ted|ting)?|"
               r"updat(?:e|ed|ing)|upgrad(?:e|ed|ing)|test(?:ed|ing|s)?|verif(?:y|ied|ying|ication)|"
               r"check(?:ed|ing|s)?|fix(?:ed|ing|es)?|repair(?:ed|ing)?|optimi[sz](?:e|ed|ing|ation)|"
               r"analy[sz](?:e|ed|ing)|analysis|improv(?:e|ed|ing|ement)|refin(?:e|ed|ing|ement)")
_EN_GENERIC = re.compile(r"(?<![a-z0-9_./:\\-])(?:" + _EN_ACTIONS + r"|"
    r"please|help|me|us|our|my|we|this|the|a|an|it|and|then|with|to|of|for|on|in|"
    r"continue|keep|resume|again|now|current|local(?:ly)?|deep(?:ly)?|carefully|thorough(?:ly)?|"
    r"first|next|all|whole|project|plugin|code|flow|workflow|feature|content|confirm(?:ed)?|"
    r"how|guide|procedure|instructions|steps|can|could|you|do|does|need|is|are)(?![a-z0-9_./:\\-])", re.I)
_ACTION = re.compile("|".join(_ZH_ACTIONS) + r"|(?<![a-z0-9_./:\\-])(?:" + _EN_ACTIONS
                     + r")(?![a-z0-9_./:\\-])", re.I)

# Require an identifiable snapshot. Ambiguous material is left to the original
# relevance gates; a generic action is not a reason to hide all project facts.
_STATE_TITLE = re.compile(r"(?:交付|发布|部署|安装|测试|升级|更新|提交)(?:状态|记录|回执|结果)|"
    r"\b(?:delivery|release|deployment|installation|test|upgrade)\s+(?:status|record|receipt|result|report)\b", re.I)
_STATE_CLAIM = re.compile(r"(?:已经|已|尚未|还未|未)(?:完成)?(?:推送|安装|部署|提交|升级|更新)|"
    r"本地提交(?:为|是|了|号为)?[\s：:`]*[a-f0-9]{7,64}(?![a-f0-9])|"
    r"(?:推送|安装|部署|提交|升级|更新)(?:已完成|完成了|完毕)|(?:测试|验收|检查)(?:已)?(?:通过|完成)|"
    r"\b(?:has|have|had|was|were|is|are)\s+(?:not\s+)?(?:yet\s+)?(?:been\s+)?"
    r"(?:pushed|installed|deployed|committed|updated|upgraded)\b|"
    r"\b(?:already|not yet)\s+(?:pushed|installed|deployed|committed|updated|upgraded)\b|"
    r"\b(?:tests?|checks?|validation)\s+(?:have\s+)?(?:passed|completed)\b", re.I)
_GUIDANCE = re.compile(r"指南|步骤|操作顺序|应当|应该|必须|不得|不要|禁止|务必|需要先|如果|否则|若已|若未|"
    r"(?:应|需)(?:先|核对|检查|验证|执行|保持|保留|确认|运行)|"
    r"(?:发布|部署|安装|测试|升级|更新)(?:前|后|时)[\s，,：:]{0,4}(?:应|需|先|必须)|"
    r"\b(?:guide|procedure|steps?|should|must|never|how to|if|when|unless|otherwise)\b", re.I)
_CONSTRAINT = re.compile(r"必须|禁止|不要|不得|保持|保留|仅限|只允许|务必|统一|偏好|以后|希望|"
                         r"(?:\b(?:must|never|always|keep|preserve|only|require|use)\b)", re.I)


def has_constraint(text):
    """Shared with work-history selection so mixed status cannot hide a constraint."""
    return bool(_CONSTRAINT.search(text))


def automatic_action_plan(query):
    """Use the original bounded prompt, before scoring removes request words.

    Remove whole phrases before tokenization: Chinese bridge bigrams such as
    '送安' cannot turn a sequence of generic actions into a concrete subject.
    History markers, versions, errors, paths and domain words are not fillers.
    """
    text = query.casefold()
    remainder = _ZH_GENERIC.sub(" ", _EN_GENERIC.sub(" ", text))
    remainder = re.sub(r"[\s。.!！?？,，;；:：、`'\"()（）]+", "", remainder)
    return {"action_only": bool(_ACTION.search(text)) and not remainder}


def generic_action_overlap(query, phrase, matches):
    """A generic four-character phrase can be the only overlap in a long task."""
    if not all(token in phrase for token in matches) or not automatic_action_plan(phrase)["action_only"]:
        return False
    # Retain direct requests for a past action even without a version number.
    return not re.search(r"(?:上一?[次轮]|最后一次|之前|此前|最近|最新|历史|以往|过去|旧版)的?\s*"
                         + re.escape(phrase), query)


def automatic_state_exclusion(body, intent, *, action_overlap=False):
    if not (intent.get("action_only") or action_overlap):
        return None
    if body.get("validation_level") not in {"reported", "model_reported"}:
        return None
    title = body.get("title", "") if isinstance(body.get("title", ""), str) else ""
    content = body.get("content", "") if isinstance(body.get("content", ""), str) else ""
    text = title + "\n" + content
    if _GUIDANCE.search(text) or has_constraint(text):
        return None
    if _STATE_TITLE.search(title) or _STATE_CLAIM.search(content):
        return "generic_delivery_status"
    return None
