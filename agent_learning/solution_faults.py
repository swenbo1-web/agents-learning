"""Local fault evidence for explicitly named solutions.

Keep title scope, live problem reports and wording edits separate. This module
never performs search, changes scores or issues its own delivery permission.
"""
import re

from .knowledge_topics import topic_text


_INVERSE_ACTION = re.compile(r"(?:取消|解除|撤销|撤回|退出)\s*$")
_DISCARD_ACTION = re.compile(
    r"(?:(?<!不要)忽略|跳过|不管|不处理|不是|并非|"
    r"(?:不要|不用|不必|无需|别|先不|暂不)再?(?:管|看|分析|排查|处理|检查|关注))\s*$")
_RESOLUTION = r"(?:解决|修复|修好|恢复|消失|处理(?:好|完(?:成)?))"
# “现在处理好” is a request. A time word alone does not establish completion.
_DONE = rf"(?:(?:已经?|早就|刚刚?){_RESOLUTION}了?|(?:刚才|昨天|今天|现在|目前){_RESOLUTION}了|不用再管了?)"
CLOSED = re.compile(_DONE + r"$|\s(?:is|was|has been) (?:fixed|resolved)\.?$", re.I)
_REOPENED = re.compile(r"(" + _DONE + r")[，,]\s*(?:但是?|不过)?(?=(?:现在|刚才|今天)?(?:又|再[次度]?|仍然)?复现)")
QUALIFIER = re.compile(r"如果|假如|是否|能否|除非|不要忽略|还[没未]|尚未|但|而是|改为|仍需|仍然|不确定|再查|然后|复现")
SYMPTOMS = {
    "column_count": re.compile(
        r"列数(?:异常|不符|错误|不一致|不匹配|不对)|(?:只剩下?|只有|仅有|识别为|解析成)\s*[一1]\s*列"
        r"|(?:字段|数据|列|交易|记录|读入|导入|解析).{0,8}(?:合并|挤|变|堆积?|集中|粘|黏)(?:到|成|在|为)?了?(?:同一|第一|一|1)个?(?:列|单元格)"
        r"|字段数(?:量)?.{0,6}(?:不符|不对|不匹配|不一致|不像).{0,6}表头"),
    "encoding": re.compile(r"乱码|编码(?:异常|错误|不匹配)|解码失败|(?:汉字|中文|文字|字符).{0,10}"
                           r"(?:问号|方框|奇怪符号|无法识别|不认识)"),
    "timeout": re.compile(r"(?i:\b(?:timeout|timed out)\b)|超时|超过等待时间|等待时间过长|等不到.{0,6}(?:响应|回复|返回|回执)|"
                          r"(?:一直|长时间).{0,6}(?:等待响应|转圈|不返回|没响应)"),
}
# A spoken fault is a relation, not an extra search term. Keep the thing
# described by the user attached to the symptom ("插图" vs "插图的边框").
FAULT_TITLES = {
    "order": re.compile(r"乱序|顺序(?:错误|错乱|异常)"),
    "stale": re.compile(r"(?:未|不)(?:刷新|更新)|仍显示(?:原|旧)"),
    "lost": re.compile(r"丢失|缺失|遗失"),
    "encoding": SYMPTOMS["encoding"],
    "effect": re.compile(r"失效|失败"),
    "blank": re.compile(r"(?:只?(?:出|印出|输出))?(?:空白页|白纸)"),
    "double": re.compile(r"翻倍"),
}
_SPOKEN = re.compile(
    r"(?P<order>(?:的?先后)?顺序(?:经常|常常|总是|有时)?(?:不对|错了|是?错的|乱了|乱的)|前后颠倒)"
    r"|(?P<stale>(?:还是|仍然?是|仍显示|依然是|又?变回)"
    r"(?:旧的?|之前的|原来的|上一个(?![\u3400-\u9fff]{1,8}的[\u3400-\u9fff]{2}))|没(?:有)?跟着变)"
    r"|(?P<lost>不见了|弄丢了|(?:全|都)?没(?:有)?了)"
    r"|(?P<encoding>(?:全是|都是|变成了?)(?:一堆|一串)?方[块框])"
    r"|(?P<effect>(?:一直|就|完全|根本)?(?:不生效|[没不]起作用))"
    r"|(?P<blank>打出来(?:全是|是)(?:一张)?白纸)"
    r"|(?P<double>(?:变成了?|是之前的)两倍)")
_TRANSFER = re.compile(r"下载|上传|导入|导出|删除|写入|读取|复制|剪切|粘贴")
_ORDINAL = re.compile(r"第[一二三四五六七八九十百0-9]{1,6}[\u3400-\u9fff]$")
# A short request can mention the entire issue as a label or as an intended
# result. These are *targets* of edits, unlike "提示超时，怎么排查？".
ARTEFACT = re.compile(
    r"翻译|(?:翻|转|改写?|译)[成为](?:简体|繁体)?[中英日俄德法韩西][文语]|演练脚本|调研问卷"
    r"|(?:单测|测试|工单|用例)(?:名称|标题|名(?=$|[，,。！？]))|(?:名叫|名为).{1,48}演示"
    r"|(?:放|写|填|插)[到进入][^，,。；;！？\n]{0,12}文档(?:中|里)?(?:用作|作为|做|当)(?:示例|反例|样例)"
    r"|这(?:句话|段话|条提示|条报错)(?:做成|改为|翻成|改成)多语言"
    r"|(?:给|为)[^，,。；;！？\n]{1,48}(?:添加|增加|加)(?:一?[张个])?(?:插图|复制按钮)"
    r"|(?:设计|写|新增|生成)[^，,。；;！？\n]{1,48}的错误提示"
    r"|(?:的|这条)提示(?:(?:改|调)(?:大|小|短|长)|缩短|缩小|放大|加长)"
    r"|(?:改|调整|修改)[^，,。；;！？\n]{1,48}的默认设置"
    r"|(?:设置|调整|修改)[^，,。；;！？\n]{1,48}(?:失效|过期|超时)时间(?:为|至|到|设为)"
    r"|这(?:句话|段话|段文字)(?:放|添|加|写|插)[到进入](?:示例|样例|文档|测试|用例)"
    r"|(?:文案|提示(?:文字|窗口)|图标|统计).{0,10}(?:改|调整|调大|缩短|放大|设计)"
    r"|(?:写|改|设计|增加|新增|添加|生成|调大|缩小).{0,48}(?:文案|图标|统计|提示文字|提示窗口)"
    r"|(?:做|画|只要|只需要|想要)一?个[^，,。；;！？\n]{1,48}的(?:图标|插图|提示窗口)"
    r"|给[^，,。；;！？\n]{1,48}加(?:一个?)?(?:统计|图标)"
    r"|(?:设置|插入|添加|加一张).{0,8}(?:翻倍|空白页)"
    r"|(?:活动|需求|功能)(?:要求|需要|希望)[^，,。；;！？\n]{1,24}翻倍")
_CLAUSE_BREAK = re.compile(r"([，,。；;！!？?\r\n]|但(?!是?(?:又|再))是?|而是|不过)")
_DENIAL = re.compile(r"(?:并非|不是|没有|并未|没|未|不再|无|不|排除|否认|(?:no|without|not) )\s*$")
_UNCERTAIN = re.compile(r"是否|是不是|有没有|不确定")
_HEALTHY = re.compile(r"(?<![不未没])(?<!没有)(?:正常|成功|正确)|没(?:有)?问题|还在$|并未")
_RESOLVED_REPLY = re.compile(
    r"(?:(?:目前|现在|后来|刚才|已经?)(?:都|也|已经?)?(?:正常了|好了|恢复了|解决了|处理好了|不再出现了)"
    r"|(?:是|那是)?(?:上周|上次|昨天|以前)的(?:问题|事)?)")
_REVISIT = re.compile(r"^(?:但(?:是)?|不过)?(?:今天|现在|刚才|我想|帮我|请)?(?:又|再次|仍然|还是|复现|复盘|追溯|为什么)")
_ADVERBS = re.compile(r"(?:却|还|也)?(?:一直|始终|仍然?|经常|总是|偶尔|有时|还是|依然)?")
_OTHER_OPERATION = re.compile(r"(?:删除|关闭|编辑|打印)\s*$")
_NEGATED_RESULT = re.compile(r"^(?:并没有复现|没有再复现|并?不是(?:报错|异常|故障|问题))了?$")
_TIMEOUT_SETTING = re.compile(r"^的?(?:时间|时长|参数|配置|阈值|上限|默认值)")
_DESIRED_RESULT = re.compile(r"^(?:是|属于)(?:新|业务|产品|正常|预期的?)?(?:需求|功能|行为|效果|结果)")
_SAME_RESULT = re.compile(
    r"(?:时|的时候|过程中|(?:成功|完成|结束|完)?(?:[以之]?后|再|接着|随后|然后))?了?"
    r"(?:才|就|却|又|也|还是|仍然?|一直|总是|经常|偶尔|有时|突然|频繁|再次|反复|始终|依然|怎么会|为什么会?)?"
    r"(?:报|提示|显示|返回)?了?")
_TIMEOUT_LINK = re.compile(r"(?:时|后|的时候|的?请求|操作|接口|过程中?)?(?:就|又|一直|总是|偶尔|经常|仍然?|"
                           r"没有|是不是|有没有|是否|会不会|为什么|怎么会)?"
                           r"(?:报|提示|出现|显示|发生|返回|等待|报错)?了?(?:请求|响应|连接)?")
_PRINT_LINK = re.compile(r"(?:时|后)?(?:打印|打|印|输出)?(?:出来)?(?:就|却|只|总是)?(?:了|打出|出现|显示|是|全是|都是|有|只有)?(?:一张|一片)?")
_WAIT_SUFFIX = re.compile(
    r"(?:时|后|以后|之后|的时候)?(?:就?(?:卡住|卡死|一直转圈|"
    r"(?:卡|停)在(?:这|[这那][里儿]|(?:请求|正在)?(?:处理|加载|排队)中)))?了?")
_FAULT_VARIANTS = {
    "stale": re.compile(r"没(?:有)?(?:刷新|更新)|还(?:停留|停)在|还是上一"
                        r"|(?:仍然?|依然|还)(?:显示|展示)(?:前|上)一?个"
                        r"(?P<owner>[\u3400-\u9fff]{1,8}?)的(?P<field>[\u3400-\u9fff]{2,12})$"),
    "lost": re.compile(r"看不[到见]|没有了"),
    "effect": re.compile(r"收不到|无法|不能|没有响应|报错|出错|异常|(?P<unsuccessful>没(?:有)?成功|未成功)"),
    "blank": re.compile(r"一片白"),
}
# Match the specific decoding failure before the generic suffix "失败".
# These status words can disqualify a literal issue in the wrong clause.
# They are not evidence for a new synonym match.
_STATUS = re.compile(r"重复|延迟")
_TERMINAL_FAULTS = {**SYMPTOMS, **FAULT_TITLES, "status": _STATUS}

# Whole, bounded reports. A pair of shared words cannot establish who did
# what to which object. Only remove the inflection inside a recognized form.
_HELP = re.compile(r"[，,]\s*(?:请问)?(?:怎么(?:办|处理|解决)|如何排查|为什么)$")
_CLICK = re.compile(r"((?:删除|关闭|撤销|撤回)[\u3400-\u9fff]{2,12}?)(?:按钮)?"
                    r"(?:怎么点|点了(?:好?几|很?多|两|三|四|五)次)(?:还是|也|都)?(?:没能|未能)([删关撤])掉")
_ORDER = re.compile(r"([\u3400-\u9fff]{2,12}?)(导[入出])(?:来|去|完)?(?:[以之]?后)?的?顺序"
                    r"(?:经常|常常|总是|有时)?(?:不对|错了|是?[错乱]的|乱了)")
_PRINT = re.compile(r"([\u3400-\u9fff]{2,12}?)(?:(?:能预览|预览正常)[，,]\s*)?"
                    r"一?打印(?:出来)?(?:一片白|只出(?:了)?(?:一张)?白纸)")
_PREVIEW_PRINT = re.compile(r"预览([\u3400-\u9fff]{2,12}?)(?:正常|没问题)[，,]\s*一?打印(?:出来)?(?:就是|全是|只出)(?:一张)?白纸")
_TRANSFER_RESULT = re.compile(
    r"([\u3400-\u9fff]{2,12}?)(导出|导入)(?:来|去|完)?(?:之后|以后|后)?(?:都是|全是|变成了?)(?:问号|方块|方框)")
_FAILED_UPLOAD = re.compile(r"(?:这个|这份)?([\u3400-\u9fff]{2,12}?)传不上去(?:[，,]\s*报错了?)?")
_FAILED_ACTION = re.compile(
    r"(?:我?(?:在[\u3400-\u9fff]{1,6})?点了(?:好?几|两|三)次[，,]\s*)?"
    r"([\u3400-\u9fff]{2,12}?)(?:还是|一直|总是|怎么也)?(撤销|撤回|删除|关闭)不掉")
_CLICK_RESULT = re.compile(r"我?点了(删除|关闭)[，,]\s*([\u3400-\u9fff]{2,12}?)(?:还是|一直|总是)?([删关])不掉")
_MERGE_LOSS = re.compile(r"合并了?(?:[两几三四五多]个)?([\u3400-\u9fff]{2,12}?)(?:之?后)?[，,]\s*"
                         r"(?:怎么)?少了(?:好几|[几一两三四五])[张条个份笔]([\u3400-\u9fff]{2,12})")
_PAID = re.compile(r"(?:支付|付(?:完|过|了)?钱)(?:之|以)?后(?:同?一笔)?([\u3400-\u9fff]{2,12}?)(?:好像)?算了两次")
_MERGED = re.compile(r"合并(?:之|以)?后[，,]\s*([\u3400-\u9fff]{2,12}?)上的([\u3400-\u9fff]{2,12}?)(?:好像)?算了两次")
_LONG_WAIT = re.compile(r"(?:过|等)了(?:好久|很久|半天)(?:也|都|还是)?没(?:有)?(?:动静|反应|响应)")


def _reported_result(text, name):
    """Extract one complete action and outcome following the named product."""
    if len(text) > 256 or not text.startswith(name):
        return None
    text = _HELP.sub("", text[len(name):].lstrip(" ：:，,").rstrip(" 。！!？?"))
    text = text.removeprefix("我这边").removeprefix("的")
    if (m := _CLICK.fullmatch(text)) and m[1][0] == m[2]:
        return "effect", m[1]
    if m := _ORDER.fullmatch(text):
        return "order", m[2] + m[1]
    if m := _PRINT.fullmatch(text):
        return "blank", "打印" + m[1]
    if m := _PREVIEW_PRINT.fullmatch(text):
        return "blank", "打印" + m[1]
    if m := _TRANSFER_RESULT.fullmatch(text):
        return "encoding", m[2] + m[1]
    if m := _FAILED_UPLOAD.fullmatch(text):
        return "effect", "上传" + m[1]
    if m := _FAILED_ACTION.fullmatch(text):
        return "effect", m[2] + m[1]
    if (m := _CLICK_RESULT.fullmatch(text)) and m[1][0] == m[3]:
        return "effect", m[1] + m[2]
    if m := _MERGE_LOSS.fullmatch(text):
        return "lost", "合并" + m[1] + "后" + m[2]
    if m := _PAID.fullmatch(text):
        return "double", "支付后" + m[1]
    if m := _MERGED.fullmatch(text):
        return "double", "合并" + m[1] + "后" + m[2]
    parts = re.split(r"[，,]\s*", text, maxsplit=1)
    if len(parts) == 2 and _LONG_WAIT.fullmatch(parts[1]):
        return "timeout", parts[0].removeprefix("点了").removeprefix("点")
    return None


class Request(dict):
    """Derived clause views live only for this query, outside its serialized key."""
    __slots__ = ("views",)

    def __init__(self, data):
        super().__init__(data)
        self.views = {}


def _clauses(text, remove_copy):
    if remove_copy:
        text = "。".join(s for s in re.split(r"[。！？\n]", text) if not ARTEFACT.search(s))
    parts = _CLAUSE_BREAK.split(text)
    healthy = " ".join(dict.fromkeys(s for s in parts[::2] if _HEALTHY.search(s)))
    # Only an immediately preceding clause separated by a comma can
    # supply a missing subject. Preserve that distinction when deduplicating.
    unique = {}
    for i in range(0, len(parts), 2):
        part = parts[i].strip()
        if part:
            # Only a bare reply can close the previous mention. A statement
            # about another object or an explicit recurrence keeps it live.
            if i + 2 < len(parts) and parts[i + 1] in ("，", ",", "？", "?"):
                reply = parts[i + 2].strip()
                denied = parts[i + 1] in ("？", "?") and reply in ("没有", "不是", "并没有")
                if (denied or _RESOLVED_REPLY.fullmatch(reply)) and not (
                        i + 4 < len(parts) and _REVISIT.match(parts[i + 4].strip())):
                    continue
            previous = parts[i - 2].strip() if i and parts[i - 1] in ("，", ",") else ""
            unique[part, previous] = None
    return text, healthy, tuple(unique)


def _view(request, remove_copy):
    text = request["text"]
    if not isinstance(request, Request):
        return _clauses(text, remove_copy)
    key = (text, remove_copy)
    if key not in request.views:
        request.views[key] = _clauses(text, remove_copy)
    return request.views[key]


def reported_scope(body, request, name, title):
    """A report can support only the exact verified issue, never an adjacent step."""
    text = request["text"]
    if len(text) > 256:
        return None
    key = ("result", name, text)
    views = request.views if isinstance(request, Request) else {}
    if key not in views:
        views[key] = _reported_result(text, name)
    report = views[key]
    if not report:
        return None
    kind, action = report
    marker = _TERMINAL_FAULTS[kind].search(title)
    if not marker or marker.end() != len(title):
        return None
    topic = title[:marker.start()]
    if kind == "timeout":
        matches = len(topic) >= 2 and action.startswith(topic) and _WAIT_SUFFIX.fullmatch(action[len(topic):])
    else:
        matches = action == topic
    if (not matches or request["negative"] or request["quoted"] or request["edition_veto"]
            or request.get("artefact") or body.get("validation_level") != "tool_success"
            or any(s.strip() not in topic_text(s) for s in (title, body["applicability"]))):
        return "subject_mismatch"
    return "reported_result"


def has_topic(text, topic):
    """A channel or record number must stand on its own, even inside Chinese text."""
    if not topic or topic not in text:
        return False
    if not (topic[0].isdigit() or topic[-1].isdigit()):
        return True
    left = r"(?<![a-z0-9_.-])" if topic[0].isdigit() else ""
    right = r"(?![a-z0-9_-]|\.\d)" if topic[-1].isdigit() else ""
    return bool(re.search(left + re.escape(topic) + right, text))


def symptoms(text):
    return [name for name, pattern in SYMPTOMS.items() if pattern.search(text)]


def join_recurrence(text):
    """Keep a bare recurrence with its fault. Never borrow another named subject."""
    return _REOPENED.sub(r"\1 ", text) if "复现" in text else text


def inverse_only(text, topic):
    return all(_INVERSE_ACTION.search(text[max(0, m.start() - 8):m.start()])
               for m in re.finditer(re.escape(topic), text))


def _step_requested(body, title, text):
    # Steps must be in the positive solution itself. Repeating a four-character
    # feature from the title or a restriction supplies no extra information.
    content = topic_text((body.get("content") or "")[:8000])
    if len(text) > 256:
        text = text[:128] + " " + text[-128:]
    return any(m[1] not in title and m[1] not in (body.get("applicability") or "") and m[1] in content
               for m in re.finditer(r"(?=([\u3400-\u9fff]{4}))", text))


def _same_action(suffix):
    # Between the action and its result accept only timing and reporting
    # words. 删除项目成员 cannot use 删除项目, even without a step separator.
    return bool(_SAME_RESULT.fullmatch(suffix))


def _live_mention(text, hit, topic, kind):
    # Bound each local check independently, even for many repetitions in a
    # single long prompt. A subject before the last contrast is not enough.
    before = text[max(0, hit.start() - 128):hit.start()].rstrip()
    after = text[hit.end():hit.end() + 32]
    if _DENIAL.search(before) and not _UNCERTAIN.search(before) and not after.startswith("吗"):
        return False
    # Do not turn 撤销申请失败 into 申请失败 or vice versa. A product
    # name may appear before the dismissal, outside a leading disclaimer.
    if kind == "effect" and topic.startswith("夜间"):
        before = re.sub(r"(?:[昨今]晚|夜里|晚上|夜间)的?", "夜间", before)
    prefix, found, suffix = before.rpartition(topic)
    if _NEGATED_RESULT.fullmatch(after):
        return False
    if found and (_DISCARD_ACTION.search(prefix) or inverse_only(before, topic)):
        return False
    if not found and kind == "effect" and _INVERSE_ACTION.fullmatch(topic[:2]) and not after.startswith(topic):
        return False
    # A shared suffix in 入职申请 / 离职申请 cannot establish the action.
    # The same transfer in reverse word order is still explicit.
    if kind == "effect" and (hit[0] in ("失败", "失效") or hit.lastgroup == "unsuccessful"):
        if found and (_OTHER_OPERATION.search(prefix) or not _same_action(suffix.strip())):
            return False
        if not found:
            return not hit.lastgroup and transposed(topic, before, fault=kind)
    if kind == "double" and "后" in topic and not found:
        return False
    if kind == "column_count":
        # 读取/导入/解析 describe the same input path. "导出" is distinct.
        # The table/edition gate checks the explicit object separately.
        return "导出" not in before or "导出" in topic
    if kind == "status":
        return bool(found and _ADVERBS.fullmatch(suffix))
    if any(action not in before for action in _TRANSFER.findall(topic)) and _TRANSFER.search(before):
        return False
    if hit.lastgroup == "field":
        return hit["owner"] in topic and topic.endswith(hit["field"])
    if hit.lastgroup == "unsuccessful":
        # Keep the action adjacent. "同步完校验没成功" describes the check.
        # Preserve schedule qualifiers rather than matching a shared suffix.
        return bool(found and _ADVERBS.fullmatch(suffix) and not _INVERSE_ACTION.search(prefix))
    if kind == "timeout" and hit[0] == "超时":
        # Keep a later action from lending its timeout to an earlier one.
        if found:
            return has_topic(before, topic) and bool(_TIMEOUT_LINK.fullmatch(suffix.strip()))
        return transposed(topic, before, fault=kind)
    if kind in ("encoding", "timeout"):
        return (has_topic(before, topic) and not inverse_only(before, topic)) or transposed(topic, before)
    if kind == "blank" and topic.startswith("打印") and len(topic) >= 4:
        _, document, tail = before.rpartition(topic[2:])
        return bool(document and _PRINT_LINK.fullmatch(tail) and (found or "打印" in tail or "打出来" in tail))
    # Keep the affected object in the clause reporting the fault. A product
    # or feature in an earlier successful step cannot supply this evidence.
    target = topic[-2:]
    return has_topic(before, target) or after.startswith((target, "任何" + target, "正常" + target))


def transposed(topic, text, *, fault=None):
    """Only the same transfer and the same concrete object, in one clause."""
    if not (4 <= len(topic) <= 12 and _TRANSFER.match(topic)):
        return False
    action, obj = topic[:2], topic[2:]
    if not re.fullmatch(r"[\u3400-\u9fff]+", obj):
        return False
    for m in re.finditer(re.escape(obj) + r"(?:一|再|的)?" + action, text):
        prefix = text[max(0, m.start() - 32):m.start()]
        if _DISCARD_ACTION.search(prefix) or _INVERSE_ACTION.search(prefix):
            continue
        if fault is None:
            return True
        suffix = text[m.end():].strip()
        if fault == "timeout" and _TIMEOUT_LINK.fullmatch(suffix):
            return True
        if fault == "effect" and _same_action(suffix):
            return True
    return False


def _continues_action(previous, hit, topic, kind):
    """A comma can omit the subject, but cannot transfer a failure to another step."""
    if not previous or hit.lastgroup:
        return False
    if hit.start() and (kind != "timeout" or not _ADVERBS.fullmatch(hit.string, 0, hit.start())):
        return False
    if not has_topic(previous, topic):
        return False
    prefix, _, suffix = previous.rpartition(topic)
    if kind == "status" and (not _ADVERBS.fullmatch(suffix)
                             or hit.string.startswith(("的是", "发生在"), hit.end())):
        return False
    if kind == "timeout":
        if not _WAIT_SUFFIX.fullmatch(suffix) or _INVERSE_ACTION.search(prefix):
            return False
    elif inverse_only(previous, topic) or (kind == "effect" and not _same_action(suffix.strip())):
        return False
    return (not _DISCARD_ACTION.search(prefix)
            and not _HEALTHY.search(previous) and not CLOSED.search(previous))


def inactive_fault(body, request, title):
    """Veto weak *and* literal matches when the named fault is not being requested."""
    if len(title) > 96:
        return False
    for kind, pattern in _TERMINAL_FAULTS.items():
        marker = pattern.search(title)
        if marker and marker.end() == len(title) and marker.start() >= 2:
            break
    else:
        return False
    # A prior editing task should not silence a later live issue.
    if kind == "status" and marker[0] not in request["text"]:
        return False
    text, healthy, clauses = _view(request, bool(request.get("artefact") and not ARTEFACT.search(title)))
    if not clauses:
        return True
    if request.get("spoken") and request["spoken"][0] == kind and text == request["text"]:
        # Spoken wording has its own evidence and scope checks below.
        return False
    topic = title[:marker.start()].strip().lower()
    patterns = (pattern, _FAULT_VARIANTS.get(kind))
    mentioned = False
    for part, previous in clauses:
        for rx in patterns:
            if rx is None or not rx.search(part):
                continue
            mentioned = True
            if CLOSED.search(part) and not QUALIFIER.search(part):
                continue
            # Do not borrow the distinguishing part of a product/operation
            # name from another clause explicitly reporting it as healthy.
            if healthy and any(m[1] not in part and m[1] in healthy
                               for m in re.finditer(r"(?=([\u3400-\u9fff]{2}))", topic)):
                continue
            for hit in rx.finditer(part):
                if kind == "status" and hit[0] != marker[0]:
                    continue
                # Exclude the parameter or explicit feature request locally.
                # A later occurrence can still describe a real incident.
                tail = part[hit.end():hit.end() + 24].lstrip()
                if ((kind == "timeout" and hit[0] == "超时" and _TIMEOUT_SETTING.match(tail))
                        or (kind == "double" and _DESIRED_RESULT.match(tail))):
                    continue
                if _live_mention(part, hit, topic, kind):
                    return False
                # "清算时卡住，等不到回执" supplies no second subject.
                if _continues_action(previous, hit, topic, kind):
                    return False
    return mentioned or not _step_requested(body, title, text)


def spoken_fault(text):
    if len(text) > 256:
        return None
    match = _SPOKEN.search(text)
    if not match or _SPOKEN.search(text, match.end()):
        return None
    # Do not borrow a second term from another sentence, or from a later
    # discussion of a different topic.
    prefix = re.split(r"[。！？!?；;\r\n]", text[:match.start()])[-1].rstrip("，, \t")
    prefix = re.sub(r"(?:怎么|为什么|怎么会|为什么会)$", "", prefix)
    if match.lastgroup == "order":
        prefix = re.sub(r"[，,]\s*条目$", "", prefix).rstrip("，, ").removesuffix("时")
    elif match.lastgroup == "encoding":
        prefix = prefix.removesuffix("里")
    return [match.lastgroup, prefix]


def fault_closed(text):
    def closed(clause):
        return bool(CLOSED.search(clause.strip()) and not QUALIFIER.search(clause))

    if closed(text.rstrip("。 ！!")):
        return True
    # A reported fault can be closed in the next clause. A closure *before*
    # the active fault does not apply to a subsequent request.
    marker = _SPOKEN.search(text) if len(text) <= 256 else None
    return bool(marker and any(closed(part) for part in
                               re.split(r"[，,。；;！!]", text[marker.end():], maxsplit=2)[:2]))


def spoken_scope(body, request, title):
    """A distinct subject and two independent literal cues, including the affected object."""
    kind, text = request["spoken"]
    target = text[-2:]
    marker = FAULT_TITLES[kind].search(title)
    if not marker:
        if any(pattern.search(title) for pattern in FAULT_TITLES.values()):
            return "subject_mismatch"
        return None
    if any(value.strip() not in topic_text(value) for value in (title, body["applicability"])):
        return "subject_mismatch"
    topic = title[:marker.start()]
    if not re.fullmatch(r"[\u3400-\u9fff]{2}", target) or inverse_only(text, target):
        return "subject_mismatch"
    ordinal = _ORDINAL.search(text)
    if ordinal and not topic.endswith(ordinal[0]):
        return "subject_mismatch"
    if kind in ("order", "encoding") and any(op not in topic for op in _TRANSFER.findall(text)):
        return "subject_mismatch"
    if target in topic:
        # The affected control must not be a parent of the title's target.
        # For reordered operations ("下载账单" / "账单下载") check both terms below.
        if (kind not in ("order", "encoding") and not topic.endswith(target)
                and not (kind == "stale" and topic.endswith(target + "详情"))):
            return "subject_mismatch"
    else:
        # A more precise name (详情视图) must actually qualify the title's
        # object (视图) in a positive passage. A restriction is not evidence.
        phrase = target + topic[-2:]
        content = (body.get("content") or "")[:8000]
        if len(phrase) != 4 or phrase not in content or phrase not in topic_text(content):
            return "subject_mismatch"
    if (body.get("validation_level") != "tool_success" or request["negative"] or request["quoted"]
            or request["edition_veto"] or request["symptoms"]):
        return None
    # For a blank printed page, 打出来 explicitly supplies the print action.
    other = text.replace(target, " ")
    if kind == "blank":
        return "named_symptom" if "打印" in topic else None
    for token in re.finditer(r"(?=([\u3400-\u9fff]{2}))", topic.replace(target, " ")):
        if token[1] in other and not inverse_only(text, token[1]):
            return "named_symptom"
    return None
