"""Bounded, request-local checks for explicitly scoped solutions.

A symptom alone is never an identity. Only corroborated declarations may rule
out a different product, or support a verified solution to a reworded fault.
"""
import re

from . import solution_faults as faults
from .knowledge_topics import topic_text


_NAME = r"[a-z][a-z0-9_-]{1,63}"
_WORD = re.compile(r"(?<![a-z0-9_./-])" + _NAME + r"(?![a-z0-9_./-])", re.I | re.ASCII)
_LABEL = re.compile(r"^\s*(?:适用(?:范围|对象|环境)|仅限于?|[只仅]?适用于|仅用于|环境|only for\b)\s*[:：]?\s*", re.I)
_SUBJECT = re.compile(
    rf"^\s*[\[【]?({_NAME}|[\u3400-\u9fff]{{2,16}}?)(?:[\]】]\s*|\s*[:：]\s*|\s+|"
    r"(?=报表|账单|清单|日报|月报|订单|数据表|登录|导出|导入))", re.I | re.ASCII)
_EDITION = re.compile(
    r"第\s*(?P<cn>[0-9]{1,6}|[一二三四五六七八九十]{1,4})\s*版|"
    r"(?:版本\s*[:：]?\s*|(?<![a-z0-9_./-])v)(?P<num>[0-9]{1,6})(?![a-z0-9_./-])", re.I)
_DIGITS = str.maketrans("一二三四五六七八九", "123456789")
_REJECT_PREFIX = (r"(?:并非|非|不是|不(?:再|要)?(?:使用|用|采用|考虑|查|支持|适用)|忽略|跳过|排除|"
                  r"\b(?:ignore|skip|exclude|not(?: using)?|without)\b)")
_REJECT_SUFFIX = r"(?:不适用|不支持|除外)"
_EXCLUDED_SCOPE = re.compile(r"不适用|除外|排除|不支持")
_EXCLUDED_VERSION = re.compile(r"^(?:请|这次|本次|先)?" + _REJECT_PREFIX + "|" + _REJECT_SUFFIX + "$", re.I)
_REJECT_BEFORE = re.compile(_REJECT_PREFIX + r"\s*$", re.I)
_REJECT_AFTER = re.compile(r"\s*" + _REJECT_SUFFIX + r"\s*(?:[，,。；;！!]|$)")
_NEGATIVE = re.compile(r"并非|不是|不再|排除|已解决|忽略|无需|不使用|无关|不涉及")
_DIAGNOSIS = re.compile(r"排查|查错|异常|失效|故障|失败|出错|报错|怎么回事|怎么办|未生效|没(?:生效|反应|有响应)"
                        r"|看不到|还是旧|未更新|不显示|不正确")
_PRESENTATION = re.compile(r"排版|样式|布局|尺寸|位置|按钮|列宽|字体|字号|图标|配色|颜色|色调|动画|图表|排序"
                           r"|圆角|圆形|方形|文字(?=放大|缩小)|页眉|页脚|边距|单位|旁边(?=加|放|增|添)")
_EDIT = re.compile(r"调整|改|换|移到|移至|移动|挪|添加|增加|新增|加[一个]|排序|放到|变成?(?=圆|方)|设为|放大|缩小")
_READ = re.compile(r"读取|读入|导入|解析")
_TABLE = re.compile(r"[\u3400-\u9fff](?:表(?!头)|清单|账单|台账|名册|通讯录|快照|日报|月报)")
_READ_OBJECT = re.compile(r"(?:导入|读取|读入|解析)([\u3400-\u9fff]{2,16}?)(?:时|后|之后|以后)")
_GENERIC_OBJECT = re.compile(r"(?:(?:原始|这个|该|的)?(?:文件|数据|表格|字段)|完成|成功|失败|的时候)")
_DISCLAIMER = re.compile(r"^(?:(?:请|这次|本次|先)?(?:忽略|跳过|排除|并非|不是|(?:不|无需|不用)再?(?:处理|检查|管)|不使用)"
                         r"|(?:please\s+)?(?:ignore|disregard|skip)\s+)\s*(.+)$", re.I)
_FAILURE = re.compile(r"[\u3400-\u9fff]{2}(?:失败|故障|异常|失效|报错|出错)")
_REPEATED_ISSUE = re.compile(
    r"(?:但(?:是)?|不过)?(?:目前|今天|现在|刚才)?([\u3400-\u9fff]{2,32}?)(?:又|再次|仍然?)(失败|失效|超时|乱码)了?")
_BLOCKED_ACTION = re.compile(r"(?:无法|没法|未能)(?:正常)?([\u3400-\u9fff]{2,8}?)(?:了)?(?=[，,。；;！!？?\s]|$)")
_READ_PREFIX = re.compile(r"([\u3400-\u9fff]{2,24})(?:读取|解析|读入|导入)列数")
_DECLARATION = re.compile(r"(?:只|仅)?适用于|仅限于?")
_PARAMETER = re.compile(
    r"(?P<field>格式|模式|配置|策略|方案|协议|模板|参数)\s*(?:为|是|[:：=])?\s*"
    r"(?P<value>[a-zA-Z][a-zA-Z0-9_-]{0,31}[0-9])(?![a-zA-Z0-9_./-])")
_HISTORY = re.compile(r"历史(?:资料|记录|版本|数据|工作|原话)|工作记录|原话|"
                      r"(?:之前|以前|上次|过去).{0,48}(?:记录|要求|资料)|\b(?:history|prior records?)\b", re.I)
_SKIP_HISTORY = re.compile(r"(?:不用|不要|无需|不必|别|跳过|忽略|不查).{0,10}(?:历史|之前|工作记录|原话)"
                           r"|\b(?:ignore|without|skip|disregard)\s+(?:the\s+)?history\b", re.I)

_DISMISSED = re.compile(r"^\s*(?:请)?(?:忽略|跳过|不必处理|不用再管)\s*([^，,。；;！!？?\n]+)"
                        r"|(?:^|[，,。；;])([^，,。；;！!？?\n]+?)(?:问题|故障)(?:并非|不是)")
_EDIT_QUOTE = re.compile(r"润色|改写|翻译|校对|修改文案|改成|改为|错别字")

def _editions(text):
    def normalize(match):
        value = (match["cn"] or match["num"]).translate(_DIGITS)
        if value.count("十") == 1:
            tens, units = value.split("十")
            return (tens or "1") + (units or "0")
        return value
    return sorted({normalize(m) for m in _EDITION.finditer(text)})


def _fault_clause(text):
    # A generic failure can be explicitly closed, but it is too weak to
    # qualify a solution for the positive symptom fallback.
    return bool(faults.symptoms(text) or _FAILURE.search(text))


def _repeats_named_issue(previous, following):
    """Only keep a product from a closed clause for the very same action and fault."""
    subject = _SUBJECT.match(previous)
    if not subject:
        return False
    repeat = _REPEATED_ISSUE.fullmatch(following.strip())
    return bool(repeat and re.sub(r"^(?:上次|之前|昨天|上周)", "", previous[subject.end():])
                == repeat[1] + repeat[2])


def active_solution_focus(query):
    """Remove complete, unqualified disclaimers only in plain fault requests."""
    if (not re.search(r"忽略|跳过|排除|非|不|无需|已|早就|除外"
                      r"|\b(?:ignore|skip|disregard|fixed|resolved)\b", query, re.I)
            or re.search(r"[「」“”‘’\"'<>《》\x60\n\r]", query)
            or not _fault_clause(query)):
        return query
    query = faults.join_recurrence(query)
    chunks = re.split(r"([，,。；;！!]|\.(?=\s))", query)
    removed = set()
    excluded_editions = set()
    for index in range(0, len(chunks), 2):
        clause = chunks[index].strip()
        # An isolated negative version is a constraint, never a recall anchor.
        # Leave compound clauses and technical identifiers untouched.
        version, count = _EXCLUDED_VERSION.subn("", clause, count=1)
        if count and _EDITION.fullmatch(version.strip()):
            excluded_editions.update(_editions(version))
            removed.add(index)
            continue
        match = _DISCLAIMER.match(clause)
        closed = faults.CLOSED.search(clause)
        end = index
        if match:
            old = match[1].strip()
            # “排除故障” asks for help. Only a named exclusion is unambiguous.
            if "排除" in clause[:match.start(1)] and _fault_clause(old):
                continue
        elif closed:
            old = clause[:closed.start()].strip()
            if not old and index > 0 and chunks[index - 1] in {"，", ","}:
                index -= 2
                old = chunks[index].strip()
            if (end + 2 < len(chunks) and chunks[end + 1] in {"，", ","}
                    and _repeats_named_issue(old, chunks[end + 2])):
                continue
        else:
            continue
        if (re.search(r"[^a-zA-Z0-9\u3400-\u9fff \t-]|(?<![a-z0-9])(?:err(?:or)?|e)[0-9]|[0-9]-"
                      r"|\b(?:if|unless|whether|but|verify|check|then)\b", old, re.I)
                or faults.QUALIFIER.search(old)
                or not (_fault_clause(old) or _WORD.fullmatch(old) or _EDITION.fullmatch(old))):
            continue
        if _EDITION.fullmatch(old):
            excluded_editions.update(_editions(old))
        removed.update(range(index, end + 1))
    if not removed:
        return query
    keep = "".join(part for i, part in enumerate(chunks) if i not in removed).strip("，,。；;！! \t")
    # With no positive choice, an excluded edition must not turn into a
    # request for every known edition.
    if excluded_editions and _fault_clause(keep):
        selected = _editions(keep)
        if not selected or excluded_editions.intersection(selected):
            return ""
    return keep


def named_query(text, ignored=()):
    clean = faults.join_recurrence(_EDITION.sub(" ", text.lower()))
    names = sorted(set(_WORD.findall(clean)).difference(ignored))[:32]
    symptoms = faults.symptoms(clean)
    diagnosis = bool(_DIAGNOSIS.search(clean))
    fields = sorted(set(_PRESENTATION.findall(clean))) if not symptoms else []
    presentation = fields if fields and not diagnosis and _EDIT.search(clean) else []
    versions = _editions(text)
    actions = _BLOCKED_ACTION.findall(clean[:8000])
    # Negation can be inside a compound sentence. Do not let an exact vN
    # match override it, even if the clause cannot safely be removed.
    veto = bool(versions) and any(
        _REJECT_BEFORE.search(text[max(0, m.start() - 32):m.start()]) or _REJECT_AFTER.match(text, m.end())
        for m in _EDITION.finditer(text))
    quoted = bool(re.search(r"[「」“”‘’\"'《》\x60]", clean))
    dismissed = _DISMISSED.search(clean[:256])
    # Dismissing an old edition or an unrelated subject is not a request to
    # suppress the active issue after the comma.
    ignored_subject = (dismissed[1] or dismissed[2]) if dismissed else ""
    return faults.Request({
            "names": names, "editions": versions, "edition_veto": veto, "symptoms": symptoms,
            "artefact": bool(faults.ARTEFACT.search(clean[:8000])),
            "spoken": faults.spoken_fault(clean), "ignored_subject": ignored_subject, "quoted": quoted,
            "dismissed": bool(quoted and _EDIT_QUOTE.search(clean) or faults.fault_closed(clean)),
            "diagnosis": diagnosis, "presentation": presentation, "fields": fields,
            "blocked_action": actions[0] if len(actions) == 1 else "",
            "negative": bool(_NEGATIVE.search(clean)), "text": clean[:8000]})


def _declared(title, scope):
    subject = _SUBJECT.match(title)
    if not subject:
        return None
    scope, labels = _LABEL.subn("", scope, count=1)
    declared = _SUBJECT.match(scope)
    if subject[1].lower() != (declared[1] if declared else scope.strip()).lower():
        return None
    rest = title[subject.end():]
    # Do not infer a product from the first word of two English sentences.
    if (not labels and re.match("[a-zA-Z]", rest)
            and not (declared and re.match(r"[\u3400-\u9fff]", scope[declared.end():]))):
        return None
    area = scope[declared.end():].strip() if declared else ""
    return subject[1].lower(), rest, area


def scope_only_phrase(body, phrase, matches):
    """The environment alone cannot identify the action in a long request."""
    scope = body.get("applicability") or ""
    if (body.get("knowledge_kind", "solution") != "solution" or phrase not in scope
            or phrase in (body.get("content") or "")):
        return False
    declared = _declared(body.get("title") or "", scope)
    if not declared:
        return False
    topic = declared[1].lower()
    scope = scope.lower()
    return not any(term in topic or term not in scope for term in matches)


def reordered_issue(body, request, matches):
    """Weak fallback for a diagnosed problem, never a mere subject mention."""
    if (not request.get("diagnosis") or request["negative"] or request["symptoms"] or request.get("edition_veto")
            or body.get("knowledge_kind", "solution") != "solution" or body.get("validation_level") != "tool_success"):
        return False
    declared = _declared(body.get("title") or "", body.get("applicability") or "")
    if not declared or request["names"] != [declared[0]] or faults.symptoms(declared[1]):
        return False
    # Require independent literal pairs in both places. Overlapping substrings
    # of a single three-character label do not count as two pieces of evidence.
    title, text = declared[1], request["text"]
    if request.get("spoken"):
        return False
    common = {s for s in matches if re.fullmatch(r"[\u3400-\u9fff]{2}", s) and s in title and s in text
              and not faults.inverse_only(text, s)}
    for part in common:
        remaining = text.replace(part, " ")
        other = title.replace(part, " ")
        if any(s in other and s in remaining for s in common):
            return True
    return False


def _has_chinese_name(text, name, rest):
    # In unsegmented text only accept a prefix after a request/word boundary
    # and a suffix that actually starts this topic. 新甲乙 is not 甲乙.
    for match in re.finditer(re.escape(name), text):
        before = text[max(0, match.start() - 4):match.start()]
        after = text[match.end():match.end() + 2]
        left = not before or re.search(r"(?:[^a-z0-9_\u3400-\u9fff-]|在|用|对|查|看|修复|处理|解决|关注|关于)$", before)
        right = not after or re.match(r"[^a-z0-9_\u3400-\u9fff-]|[的里上中]", after) or after == rest[:2]
        if left and right:
            return True
    return False


def _topic(title, symptom):
    prefix = title[:faults.SYMPTOMS[symptom].search(title).start()]
    if symptom == "column_count":
        prefix = _READ.sub("", prefix)
    return _EDITION.sub("", prefix).strip(" 的：:，,").lower()


def _different_topic(topic, symptom, text):
    if len(topic) < 2:
        return False
    if topic.isascii():
        return not re.search(r"(?<![a-z0-9_-])" + re.escape(topic) + r"(?![a-z0-9_-])", text)
    if topic in text:
        if not faults.has_topic(text, topic):
            return True
        name = re.escape(topic)
        # Even when no inverse solution is indexed, 取消订阅 cannot use 订阅.
        # Keep a separate positive occurrence, e.g. 退出登录后重新登录.
        if faults.inverse_only(text, topic):
            return True
        return bool(re.search(name + r"(?:无关|没有关系|不相关)|(?:不涉及|排除|忽略)" + name, text))
    if symptom != "column_count":
        return True
    # A generic read can be disambiguated by the caller's shortlist. A
    # different, explicit input object cannot be fixed by a higher text score.
    return (bool(_TABLE.search(text.replace("表格", "")))
            or any(not _GENERIC_OBJECT.fullmatch(m[1]) for m in _READ_OBJECT.finditer(text))
            or any(not _GENERIC_OBJECT.fullmatch(m[1]) for m in _READ_PREFIX.finditer(text)))


def _area_only(body, request, title, area):
    """A declared feature repeated in the title cannot also identify a fault."""
    if not area or len(area) > 64:
        return False
    area = _EDITION.sub(" ", area).strip(" ，,")
    if not re.fullmatch(r"[\u3400-\u9fff]{4,24}", area) or not title.startswith(area):
        return False
    issue = title[len(area):].strip()
    text = request["text"]
    if area not in text and "的" not in area:
        text = text.replace("的", "")
    if (area not in text or title in text or not re.fullmatch(r"[\u3400-\u9fff]{2,32}", issue)
            or re.fullmatch(r"(?:操作|使用)?(?:流程|方法|指南|步骤|说明|教程)", issue)):
        return False
    # Ignore the shared feature before looking for a detail of the issue or
    # an independently quoted step. Retain normal scoring and evidence gates.
    remaining = text.replace(area, " ")
    if any(term in remaining and (len(issue) == 2 or term not in {"缺失", "失败", "异常", "错误"})
           for term in (issue[i:i + 2] for i in range(len(issue) - 1))):
        return False
    content = (body.get("content") or "")[:8000]
    if len(remaining) > 256:
        remaining = remaining[:128] + " " + remaining[-128:]
    return not any(m[1] in content for m in re.finditer(r"(?=([\u3400-\u9fff]{4}))", remaining))


def _other_failed_action(body, request, title):
    """A shared artifact can support several unrelated actions."""
    action = request.get("blocked_action")
    if not action or action in {"使用", "运行", "工作", "操作", "生效", "恢复"}:
        return False
    if not title.endswith(("失败", "失效")) or title[:-2] in request["text"]:
        return False
    evidence = title + " " + (body.get("content") or "")[:8000]
    return not any(action[i:i + 2] in evidence for i in range(len(action) - 1))


def _different_detail(body, request, title):
    """A feature phrase like 打印入库单 also occurs in unrelated layout requests."""
    text = request["text"]
    if title in text:
        return False
    if (faults.FAULT_TITLES["order"].search(title) and not re.search(r"顺序|乱序|次序|先后|颠倒", text)
            and (request["diagnosis"] or re.search(r"卡住|停住|崩溃|闪退", text))):
        return True
    fields = request.get("fields")
    if not fields or any(field in title for field in fields):
        return False
    # A prompt naming the fault or an applicable step still has independent
    # evidence, even when the feature name is the only long matching phrase.
    patterns = [pattern for pattern in faults.FAULT_TITLES.values() if pattern.search(title)]
    if not (patterns or faults.symptoms(title)) or any(pattern.search(text) for pattern in patterns):
        return False
    content = topic_text((body.get("content") or "")[:8000])
    return not any(field in content for field in fields)


def solution_scope(body, request):
    if body.get("knowledge_kind", "solution") != "solution":
        return None
    title, scope = body.get("title") or "", body.get("applicability") or ""
    if request["editions"]:
        editions = _editions(scope)
        if editions and (request.get("edition_veto") or len(editions) != 1 or editions != request["editions"]
                         or _EXCLUDED_SCOPE.search(scope)):
            return "edition_mismatch"
    declared = _declared(title, scope)
    if not declared:
        return None
    name, rest, area = declared
    text = request["text"]
    names = set(request["names"])
    if name.isascii():
        present = name in names
    else:
        present = _has_chinese_name(text, name, rest)
    if not present and (names or not name.isascii() or _EDITION.search(scope) or faults.symptoms(rest)):
        return "subject_mismatch"
    ignored = request.get("ignored_subject", "")
    if present and (request.get("dismissed") or name in (_WORD.findall(ignored) if name.isascii() else ignored)):
        return "subject_mismatch"
    # Changing a save button is not a request for the save procedure.
    if present and request.get("presentation") and not any(
            field in rest or field in (body.get("content") or "") for field in request["presentation"]):
        return "subject_mismatch"
    symptoms = request["symptoms"]
    check_topic = present and not any(a != name for a in request.get("specific", ()))
    if check_topic and not symptoms and not names.difference({name}):
        result = faults.reported_scope(body, request, name, rest)
        if result:
            return result
    kinds = faults.symptoms(rest) if symptoms else []
    if kinds and not set(symptoms).intersection(kinds):
        return "subject_mismatch"
    single = len(symptoms) == 1 and kinds == symptoms
    if single:
        symptom = symptoms[0]
        topic = _topic(rest, symptom)
        transposed = (symptom != "column_count" and topic not in text and body.get("validation_level") == "tool_success"
                      and faults.transposed(topic, text))
        if not transposed and _different_topic(topic, symptom, text):
            return "subject_mismatch"
    # A missing product name cannot turn a longer operation into a prefix
    # match. This veto never qualifies an unnamed query for a weak fallback.
    unnamed_failure = (not present and not names and not request.get("specific")
                       and rest.endswith(("失败", "失效")) and rest[-2:] in text)
    if (check_topic or unnamed_failure) and faults.inactive_fault(body, request, rest):
        return "subject_mismatch"
    if not kinds:
        if check_topic:
            if _other_failed_action(body, request, rest):
                return "subject_mismatch"
            if not names.difference({name}):
                if request.get("spoken"):
                    result = faults.spoken_scope(body, request, rest)
                    if result:
                        return result
                elif _different_detail(body, request, rest):
                    return "subject_mismatch"
            if _area_only(body, request, rest, area):
                return "subject_mismatch"
        return None
    if not single:
        return None
    if symptom == "column_count":
        names -= {"csv", "tsv"} - {name}
    if (present and not names.difference({name}) and not request["negative"]
            and body.get("validation_level") == "tool_success"):
        read = (symptom == "column_count" and _READ.search(body.get("content", ""))
                and re.search(r"读取|读入|导入|解析|分隔符|字段|单元格|切列", text))
        if read or transposed or len(topic) >= 2 and topic in text:
            return "named_symptom"
    return None


def scope_conflict(body, request):
    return solution_scope(body, request) in ("subject_mismatch", "edition_mismatch")


def requested_edition(body, request):
    """Break manual search ties only for an explicit product and a single positive edition."""
    if (len(request["editions"]) != 1 or request.get("edition_veto") or request["negative"]
            or body.get("knowledge_kind", "solution") != "solution"):
        return False
    title, scope = body.get("title") or "", body.get("applicability") or ""
    declared = _declared(title, scope)
    if not declared or _EXCLUDED_SCOPE.search(scope) or _editions(scope) != request["editions"]:
        return False
    name, rest, _ = declared
    title_editions = _editions(title)
    if title_editions and title_editions != request["editions"]:
        return False
    return name in request["names"] if name.isascii() else _has_chinese_name(request["text"], name, rest)


def edition_anchor(body, anchor, request):
    """Only a named, matching solution may satisfy vN via a declared 第N版."""
    if not (request and request["symptoms"] and request["editions"] == [anchor[1:]]
            and re.fullmatch(r"v[0-9]{1,6}", anchor) and body.get("knowledge_kind", "solution") == "solution"):
        return False
    scope = body.get("applicability") or ""
    declared = _declared(body.get("title") or "", scope)
    return bool(declared and declared[0] in request["names"] and _editions(scope) == request["editions"])


def work_declaration(body):
    """Only a public conclusion with an explicit scope can constrain a solution."""
    if body.get("type") not in {"public_summary", "work_summary"} or body.get("reference_role") == "task_handoff":
        return None
    parts = _DECLARATION.split(body.get("summary", "")[:500], maxsplit=1)
    if len(parts) != 2:
        return None
    title, scope = parts
    return {"title": title.rstrip(" ，。:："), "applicability": re.split(r"[。；;\n]", scope, maxsplit=1)[0]}


def _history_requested(query):
    return _HISTORY.search(query) and not _SKIP_HISTORY.search(query)


def optional_edition_conflicts(solutions, work, query, candidate=None):
    """Resolve version ties before recording any optional exposure.

    A weaker source cannot displace a verified answer. An explicit history
    request still gets the usual indexed records with their evidence labels.
    """
    if not work or _history_requested(query):
        return set()
    editions, optional = {}, {}

    def collect(body, key=None):
        if not body or body.get("knowledge_kind", "solution") != "solution":
            return
        title, scope = body["title"], body["applicability"]
        versions = _editions(scope)
        if versions and _declared(title, scope):
            name = title.casefold()
            editions.setdefault(name, set()).update(versions)
            if key:
                optional[key] = name

    for item in work:
        collect(work_declaration(item), ("work", item["memory_id"]))
    if not optional:
        return set()
    for item in solutions:
        collect(item)
    if candidate:
        collect(candidate, ("candidate", candidate["candidate_id"]))
    return {key for key, name in optional.items() if len(editions[name]) > 1}


def conflicting_recipe(work, solutions, query):
    """Avoid adding a second parameter value to a currently verified answer."""
    if (work.get("type") not in {"public_summary", "work_summary"}
            or work.get("reference_role") == "task_handoff" or _history_requested(query)):
        return False
    text = work.get("_conclusion_preview") or work.get("summary", "")
    hints = _PARAMETER.findall(text)
    if not hints:
        return False
    for item in solutions:
        if (item.get("knowledge_kind") != "solution" or not item.get("current_tool_success")
                or not text.startswith(item["title"]) or not _declared(item["title"], item["applicability"])):
            continue
        settings = _PARAMETER.findall(item["content"])
        for field, value in hints:
            choices = {v for k, v in settings if k == field}
            if len(choices) == 1 and value not in choices:
                return True
    return False


def ambiguous_solution_ids(items, request):
    """Resolve conflicting variants together, before budget or recent-exposure filtering."""
    groups, topics = {}, {}
    for item in items:
        if item.get("knowledge_kind") != "solution":
            continue
        scope = item.get("applicability") or ""
        declared = _declared(item["title"], scope)
        if not declared:
            continue
        name, rest, _ = declared
        editions = _editions(scope)
        if editions and not request["editions"]:
            groups.setdefault(item["title"].casefold(), {}).setdefault(tuple(editions), set()).add(item["knowledge_id"])
        symptoms = request["symptoms"]
        if len(symptoms) == 1 and faults.symptoms(rest) == symptoms:
            topic = _topic(rest, symptoms[0])
            if topic and topic in request["text"]:
                topics.setdefault(name, {})[item["knowledge_id"]] = topic
            elif topic and symptoms[0] == "column_count":
                groups.setdefault((name, "column_count"), {}).setdefault(topic, set()).add(item["knowledge_id"])
    ambiguous = {key for variants in groups.values() if len(variants) > 1 for ids in variants.values() for key in ids}
    # A shorter label fully contained in another selected label is not
    # independent evidence unless it also occurs on its own in the request.
    for matches in topics.values():
        for key, short in matches.items():
            if any(short != long and short in long and short not in request["text"].replace(long, "")
                   for long in matches.values()):
                ambiguous.add(key)
    return ambiguous
