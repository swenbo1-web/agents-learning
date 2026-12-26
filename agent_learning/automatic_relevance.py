"""Conservative automatic-only query and delivery-state relevance rules.

This is a material-selection rule, not an expiry, source-health or permission
decision. Manual recall, concrete topics and independent context notices retain
their existing contracts.
"""
from __future__ import annotations

import re

from .solution_scope import active_solution_focus


BACKGROUND_SUMMARY_AGE = 30 * 86400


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
        return _business_focus(active_solution_focus(query))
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
    return _business_focus("".join(output))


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


# Only a separate, unambiguous retention clause is secondary. In particular,
# "keep X" may itself be the task and "keep X and fix Y" has two subjects.
_PRESERVE = re.compile(
    r"(?:(?:同时|并且?|仍然?|务必|需要|必须)?(?:保留(?!字(?!段)|时间|期限)|保持(?=.+不变$))"
    r"|(?:(?:and|while)\s+)?(?:keep(?:ing)?|preserv(?:e|ing))\s+)(.+)", re.I)
_OTHER_REQUEST = re.compile(
    r"并(?!发|行)|同时|然后|是否|如何|为什么|怎么|异常|失败|报错|依旧|仍然|需要|修复|优化|检查|核对|验证|调整"
    r"|^(?=[a-z]+ing\b)(?:" + _EN_ACTIONS + r")\b"
    r"|\b(?:and|but|then|why|how|when|if|also|fails?|errors?|broken|not)\b", re.I)


def preservation_parts(query):
    """Separate a concrete request from its preservation clause for ranking."""
    if (len(query) > 2048 or not re.search(r"保留|保持|\b(?:keep|preserv)", query, re.I)
            or any(c in query for c in ('`', '"', "“", "「", ">", "?", "？"))):
        return None
    parts = [s.strip() for s in re.split(r"[,，;；。\n]|[.](?=\s|$)", query) if s.strip()]
    if len(parts) < 2:
        return None
    primary, preserved = [], []
    for part in parts:
        match = _PRESERVE.fullmatch(part)
        if not match:
            primary.append(part)
        elif _OTHER_REQUEST.search(match[1]):
            return None
        else:
            preserved.append(match[1])
    main = " ".join(primary)
    if not preserved or not _ACTION.search(main):
        return None
    return main, _ZH_GENERIC.sub(" ", _EN_GENERIC.sub(" ", main)), " ".join(preserved)


# A shared four-character object can qualify by itself in a long Chinese
# request. Only disambiguate it when both sides identify an exclusive use.
_WASTE_DATA = re.compile(r"(?:垃圾|冗余|无用|多余|无关)数据|\b(?:junk|unnecessary|redundant|irrelevant) data\b", re.I)
_MODEL_INPUT = re.compile(
    r"(?:模型|上下文|提示词|LLM)[^，。！？；\n]{0,24}(?:输入|注入|token)|"
    r"(?:精简|减少|压缩)(?:上下文|提示词)|"
    r"(?:输入|传给|发给|喂给|送入|注入)(?:到|给)?(?:大?模型|上下文|提示词)|"
    r"\b(?:(?:model|llm|prompt) inputs?|input tokens?|context window)\b", re.I)
_STORAGE = re.compile(
    r"磁盘|硬盘|本地(?!大?模型)|工作区|目录|文件|缓存|存储空间|(?:试验|实验)垃圾数据|"
    r"(?:试验|实验|研究|测量|任务)(?:已)?(?:结束|完成|收尾)|"
    r"\b(?:disk|drive|local|folders?|files?|directories|directory|cache|storage)\b", re.I)
_DISPOSE = re.compile(r"清[除理空]|删[除掉]|移除|释放|回收|\b(?:delete|remove|purge|clean(?:up| up)?)\b", re.I)
_PRESERVE_DATA = re.compile(
    r"(?:禁止|不要|不能|不得|切勿|请勿)(?:删除|移除|清[理空除])|保留(?:全部|所有)?(?:原始|原件|来源)|"
    r"\b(?:(?:never|do not|don't|must not) (?:delete|remove|purge)|(?:keep|preserve) (?:the )?(?:originals?|raw|source))\b",
    re.I)


def data_preservation_order(text, *, leading=False):
    return bool(_PRESERVE_DATA.match(text) if leading else _PRESERVE_DATA.search(text))


def _data_purpose(text):
    if not _WASTE_DATA.search(text):
        return None
    model = bool(_MODEL_INPUT.search(text))
    storage = bool(_STORAGE.search(text) and _DISPOSE.search(text))
    if model == storage:
        return None
    return "model_input" if model else "storage"


_TEST_SUBJECT = re.compile(r"测试|回归|用例|验收|检查|验证|\b(?:tests?|checks?|regression|validation|pytest)\b", re.I)
_TEST_OUTCOME = re.compile(
    r"(?<!\d)\d{1,9}(?:\s{0,4}/\s{0,4}\d{1,9})?(?:\s{0,4}[项个条])?(?:\s{0,4}(?:测试|用例|检查|回归))?"
    r"\s{0,4}(?:全部|均|已)?(?:通过|失败|跳过)|(?:通过|失败|跳过)\s{0,4}[:：]?\s{0,4}\d{1,9}\s{0,4}项|"
    r"\b\d{1,9}\s+(?:(?:tests?|checks?)\s+)?(?:passed|failed|skipped)\b|"
    r"\bpassing (?:tests?|checks?)\s*[:=]?\s{0,4}\d{1,9}/\d{1,9}\b", re.I)
_STAGE_STATUS = re.compile(
    r"(?:阶段|本批|首批|本轮|交付|发版|发布|部署|安装|验证|验收).{0,20}(?:状态|进度|回执|结果|报告|未完成)|"
    r"\b(?:stage|phase|batch|delivery|release|deployment|installation)\b.{0,24}"
    r"\b(?:status|progress|report|results?)\b", re.I)
_STAGE_RESULT = re.compile(
    r"(?:已|尚未|仍未)(?:完成|验收|交付|打包)|(?:交付|验收|打包)(?:已完成|未完成|通过)|"
    r"\b(?:completed|accepted|delivered|packaged|pending delivery)\b", re.I)
_REUSABLE_METHOD = re.compile(
    r"修复(?:方式|方法|步骤)|解决(?:办法|方法)|正确做法|前置条件|(?:应|需|需要)(?:指定|提供|使用|遵循)|"
    r"\b(?:workaround|mitigation|instructions?|prerequisites?)\b", re.I)
_RULE_TITLE = re.compile(r"规则|规范|约定|约束|方法|原则|机制|方案$|\b(?:policy|rules?|constraints?|procedure)\b", re.I)


def reusable_guidance(title, text):
    return _RULE_TITLE.search(title) or _GUIDANCE.search(text) or has_constraint(text) or _REUSABLE_METHOD.search(text)


_PHASE = re.compile(
    r"第\s*([1-9]\d?|[一二三四五六七八九]?十[一二三四五六七八九]?|[一二三四五六七八九])\s*阶段"
    r"|\b(?:phase|stage)\s+([1-9]\d?)(?!\w|[.:-]\d)", re.I)
_PHASE_DIGITS = str.maketrans("一二三四五六七八九", "123456789")
_RETROSPECTIVE = re.compile(
    r"回顾|复盘|历史|前一阶段|上个阶段|上一阶段|此前|之前|对比|比较|跨阶段|"
    r"\b(?:prior|previous|earlier|history|historical|retrospective|compare|comparison|versus|vs)\b", re.I)
# In a past tally, counting missing samples in the denominator can look
# like a retention order. Match the whole observation, never a verb alone.
_TALLY = re.compile(r"\d[ \t]*(?:[/／][ \t]*\d|[%％个份条次项例题组])")
_RETENTION_INTENT = re.compile(r"要求|建议|规定|指令|请(?!求)|默认|后续|今后|未来|(?:下|每)一?(?:次|轮|批|阶段)")
_DENOMINATOR_OBSERVATION = re.compile(
    r"(?:^|(?<=[，,。；;\n]))[ \t]*(?:其中)?(?:\d{1,9}[ \t]*[个份条次项例题组][ \t]*)?"
    r"(?:缺失|失败|超时|未完成|未返回|跳过)的?(?:答复|回复|响应|样本|请求|用例|记录)"
    r"(?:仍然?|已|均|也|都)?保留(?:在|于)(?:统计|总)?分母(?:中|内)?(?=[ \t]*(?:[，,。；;.\r\n]|$))")


def _phase_number(marker):
    digits = (marker[1] or marker[2]).translate(_PHASE_DIGITS)
    tens, sep, ones = digits.partition("十")
    return int(tens or 1) * 10 + int(ones or 0) if sep else int(digits)


def single_stage(text):
    """A phase label and its following text, only for an unambiguous stage."""
    marker = _PHASE.search(text)
    if marker and not _PHASE.search(text, marker.end()) and not _RETROSPECTIVE.search(text):
        return _phase_number(marker), text[marker.end():].lstrip(" \t，,。.;；")


def task_phrases(detail, *, from_baseline=False):
    """Only the objective clause can supply phrases for a spare fact title."""
    if _PHASE.search(detail):
        return ()
    if from_baseline:
        # In “从 K2 上轮实验继续，改进管线调度”, the first clause is history.
        parts = re.split(r"[，,]\s*(?=优化|改进|调整|只改|推进)", detail, maxsplit=1)
        if len(parts) != 2:
            return ()
        detail = parts[1]
    detail = re.split(r"[，,。.;；\n]", detail.casefold(), maxsplit=1)[0]
    detail = _ZH_GENERIC.sub(" ", _EN_GENERIC.sub(" ", detail))
    detail = re.sub(r"改进|推进|调整|模块|研发|开发|优化", " ", detail)
    phrases = re.findall(r"(?=([\u3400-\u9fff]{4}))", detail)
    phrases.extend(re.findall(r"(?=\b([a-z]{3,} [a-z]{3,})\b)", detail))
    return tuple(dict.fromkeys(phrases))[:12]


def stage_focus(query):
    """Use a single explicit stage and its objective, not the shared project prefix."""
    stage = single_stage(query)
    if not stage:
        return None
    detail = _ZH_GENERIC.sub(" ", _EN_GENERIC.sub(" ", stage[1].casefold()))
    phrases = set(re.findall(r"(?=([\u3400-\u9fff]{4}))", detail))
    words = set(re.findall(r"\b[a-z][a-z0-9]{3,}\b", detail))
    if phrases or len(words) >= 2:
        return stage[0], phrases, words
    return None


def stage_background(focus, body, topic):
    """Only downgrade earlier self-reported facts lacking a direct subject match."""
    if (not focus or body.get("validation_level") != "reported" or body.get("category") != "project"
            or body.get("knowledge_kind") != "fact"):
        return False
    title, content = body.get("title"), body.get("content")
    if not isinstance(title, str) or not isinstance(content, str):
        return False
    marker = _PHASE.search(title)
    number, phrases, words = focus
    if not marker or _phase_number(marker) >= number or _PHASE.search(title, marker.end()):
        return False
    # Only mask for this guidance check. Direct matches, history, report
    # expiry and the stored evidence all use the original text.
    guidance = title + "\n" + content
    if ("保留" in content and "分母" in content and (_STAGE_STATUS.search(title) or _TALLY.search(content))
            and not _RETENTION_INTENT.search(guidance)):
        guidance = title + "\n" + _DENOMINATOR_OBSERVATION.sub(" ", content)
    if reusable_guidance(title, guidance):
        return False
    if any(_phase_number(match) == number for match in _PHASE.finditer(topic["content"])):
        return False
    # A matching scope/limitation by itself is not evidence about the objective.
    text = (topic["title"] + "\n" + topic["content"]).casefold()
    return not (any(phrase in text for phrase in phrases)
                or words and words.intersection(re.findall(r"\b[a-z][a-z0-9]{3,}\b", text)))


def report_expiry(body, created, *, evidence=()):
    """Use the revision and latest supporting observation, never a date in prose."""
    if body.get("validation_level") != "reported" or not isinstance(created, (float, int)) or created <= 0:
        return None
    title, content = body.get("title"), body.get("content")
    if not isinstance(title, str) or not isinstance(content, str):
        return None
    text = title + "\n" + content
    if not ((_TEST_SUBJECT.search(text) and _TEST_OUTCOME.search(text)) or
            (_STAGE_STATUS.search(title) and (_STATE_CLAIM.search(content) or _STAGE_RESULT.search(content)))):
        return None
    if reusable_guidance(title, text):
        return None
    # Delayed review or publication does not renew a past test result.
    latest = max((event["created"] for event in evidence
                  if isinstance(event.get("created"), (int, float)) and event["created"] > 0), default=created)
    return min(created, latest) + BACKGROUND_SUMMARY_AGE


# Cache markers share the context's task, host and compaction boundaries.
AWAITING_GOAL = "awaiting_goal"
GOAL_READY = "goal_ready"
_COORDINATION = re.compile(
    r"(?:在|于)?(?:当前|这个|此|本|该)(?:对话|会话|聊天)(?:中|里|内)?|"
    r"下一?轮|本轮|这轮|独立|单独|自行|突破瓶颈|"
    r"\b(?:independently|next round|in (?:this|the current) (?:chat|conversation))\b", re.I)
_COORDINATION_WORK = re.compile(
    r"优化|推进|继续|突破瓶颈|完成|改进|处理|"
    r"\b(?:continue|proceed|optimi[sz]e|improve|finish|complete)\b", re.I)
_COORDINATION_FILLER = re.compile(
    r"请|帮我|我们|先|再|并且|并|接着|进一步|进行|深度|直接|吧|一下|的|"
    r"\b(?:please|first|then|and|the|work|it)\b|[\s。.!！,，;；:：、]+", re.I)


def coordination_only(query):
    """An instruction about where/how to continue, with no business subject.

    Only consume whole known phrases. Questions, history, paths, identifiers,
    errors and even a single unrecognized noun keep their normal recall path.
    """
    if not query or len(query) > 256 or not _COORDINATION.search(query) or not _COORDINATION_WORK.search(query):
        return False
    rest = _COORDINATION.sub(" ", _COORDINATION_WORK.sub(" ", query))
    return not _COORDINATION_FILLER.sub("", rest)


def _without_coordination(query):
    """Do not score a separate instruction about the chat as a four-character topic."""
    if (len(query) > 2048 or not _COORDINATION.search(query) or coordination_only(query)
            or any(marker in query for marker in ('`', '"', "'", "“", "「", ">", "/", "\\"))):
        return query
    parts = re.split(r"([，。；\n]|[,;.](?=\s))", query)
    first, last = 0, len(parts) - 1
    while first < last and coordination_only(parts[first]):
        first += 2
    end = last
    while end > first and not parts[end].strip():
        end -= 2
    while end > first and coordination_only(parts[end]):
        end -= 2
        last = end
    if first == 0 and last == len(parts) - 1:
        return query
    return "".join(parts[first:last + 1]).strip() or query


# Inspection verbs are normally dropped from scoring. When only a generic
# noun remains, require a direct connection to an inspection in the source.
_ZH_INSPECTION = re.compile(
    r"(?:(?:请|麻烦)你?)?(?:帮我(?:们)?|帮忙)?(?:深度|仔细|详细|认真|全面)?"
    r"(?P<verb>检查|核对|分析)(?:一下|下|一遍)?(?:我们?的|当前的?|这个|本|该)?"
    r"(?P<subject>插件|项目|代码|流程|功能)(?:一下|吧)?")
_EN_INSPECTION = re.compile(
    r"(?:(?:can|could) you )?(?:please )?(?P<verb>check|analy[sz]e) "
    r"(?:(?:the|this|my|our) )?(?:current )?(?P<subject>project|code|plugin|flow|workflow|feature)", re.I)
_INSPECTION_VERB = r"(?:检查|核对|自检|排查|诊断|检测|验证|分析|审查|审核|体检)"
_INSPECTION_LINK = r"[^。，、！？：；,.!?;:\r\n]{0,8}"
_INSPECTION_EVIDENCE = {
    subject: re.compile(subject + _INSPECTION_LINK + _INSPECTION_VERB + "|" +
                        _INSPECTION_VERB + _INSPECTION_LINK + subject)
    for subject in ("插件", "项目", "代码", "流程", "功能")}
_EN_INSPECTION_VERB = r"\b(?:check(?:s|ed|ing)?|inspect(?:ion)?|review|diagnostics?|verify|analysis|analy[sz]e)\b"
_EN_INSPECTION_LINK = r"(?:[ \t-]+[a-z]+){0,4}[ \t-]+"
_INSPECTION_EVIDENCE.update({
    subject: re.compile(r"\b" + subject + r"s?\b" + _EN_INSPECTION_LINK + _EN_INSPECTION_VERB + "|" +
                        _EN_INSPECTION_VERB + _EN_INSPECTION_LINK + r"\b" + subject + r"s?\b", re.I)
    for subject in ("project", "code", "plugin", "flow", "workflow", "feature")})


def _inspection(query):
    if len(query) > 96:
        return None
    text = query.strip().rstrip("。！？.!?").rstrip()
    return _ZH_INSPECTION.fullmatch(text) or _EN_INSPECTION.fullmatch(text)


def _business_focus(query):
    query = _without_coordination(query)
    inspection = _inspection(query)
    if not inspection:
        return query
    separator = " " if inspection["subject"].isascii() else ""
    return inspection["verb"] + separator + inspection["subject"]


def automatic_action_plan(query, *, specific=False):
    """Use the original bounded prompt, before scoring removes request words.

    Remove whole phrases before tokenization: Chinese bridge bigrams such as
    '送安' cannot turn a sequence of generic actions into a concrete subject.
    History markers, versions, errors, paths and domain words are not fillers.
    """
    text = query.casefold()
    remainder = _ZH_GENERIC.sub(" ", _EN_GENERIC.sub(" ", text))
    remainder = re.sub(r"[\s。.!！?？,，;；:：、`'\"()（）]+", "", remainder)
    intent = {"action_only": bool(_ACTION.search(text)) and not remainder}
    purpose = None if specific else _data_purpose(text)
    if purpose:
        intent["data_purpose"] = purpose
    if coordination_only(text):
        intent["coordination_only"] = True
    elif intent["action_only"]:
        inspection = _inspection(text)
        if inspection:
            intent["inspection_subject"] = inspection["subject"]
    return intent


def generic_action_overlap(query, phrase, matches):
    """A generic four-character phrase can be the only overlap in a long task."""
    if not all(token in phrase for token in matches) or not automatic_action_plan(phrase)["action_only"]:
        return False
    # Retain direct requests for a past action even without a version number.
    return not re.search(r"(?:上一?[次轮]|最后一次|之前|此前|最近|最新|历史|以往|过去|旧版)的?\s*"
                         + re.escape(phrase), query)


def automatic_state_exclusion(body, intent, *, action_overlap=False):
    if intent.get("coordination_only"):
        return "coordination_only"
    action = intent.get("action_only") or action_overlap
    if not (action or intent.get("data_purpose")):
        return None
    title = body.get("title", "") if isinstance(body.get("title", ""), str) else ""
    content = body.get("content", "") if isinstance(body.get("content", ""), str) else ""
    text = title + "\n" + content
    if intent.get("data_purpose"):
        # A generic 'local project' applicability label does not make a
        # prompt filter a file deletion. Preserve explicit retention rules.
        purpose = _data_purpose(text)
        if purpose and purpose != intent["data_purpose"] and not data_preservation_order(text):
            return "data_purpose_mismatch"
    if not action:
        return None
    inspection = _INSPECTION_EVIDENCE.get(intent.get("inspection_subject"))
    if inspection and not inspection.search(text):
        return "generic_inspection_without_subject_evidence"
    if body.get("validation_level") not in {"reported", "model_reported"}:
        return None
    if _GUIDANCE.search(text) or has_constraint(text):
        return None
    if _STATE_TITLE.search(title) or _STATE_CLAIM.search(content):
        return "generic_delivery_status"
    return None
