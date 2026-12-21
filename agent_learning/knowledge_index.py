"""可重建的 active 知识投影；正文、修订和来源仍由 SQLite 权威表保存。"""
from __future__ import annotations

import json
import hashlib
import re
import sqlite3
import time
from .query_language import LANGUAGE_VERSION, canonical_text, recall_terms, matched_labels
from .automatic_relevance import (BACKGROUND_SUMMARY_AGE, automatic_action_plan, automatic_state_exclusion,
                                  data_preservation_order, generic_action_overlap, preservation_parts, report_expiry,
                                  stage_background, stage_focus)
from .semantic_retrieval import SemanticRetrievalMixin
from .knowledge_topics import focused_settings, topic_body
from .solution_scope import (active_solution_focus, edition_anchor, named_query, reordered_issue, requested_edition,
                             scope_conflict, scope_only_phrase, solution_scope)


INDEX_VERSION = 7
_WORD_PART = r"[\w\u0300-\u036f]+"
_WORD_TAIL = r"(?:(?:[./:-]|:/)\.?" + _WORD_PART + r")"
# Keep the complete technical identity before emitting searchable components.
# Plain Chinese prose still uses the existing bigram/character lane. A dotfile
# or a Unicode path must never silently become just its ASCII basename.
_WORDS = re.compile("|".join((r"c\+\+(?:[0-9]+)?", r"c#",
    r"(?:\.{1,2}/)+\.?" + _WORD_PART + _WORD_TAIL + "*",
    r"\." + _WORD_PART + _WORD_TAIL + "*",
    _WORD_PART + _WORD_TAIL + "+", r"[a-z0-9_]+", r"[\u3400-\u9fff]+")))
_CHINESE = re.compile(r"[\u3400-\u9fff]+\Z")
_FIELD_WEIGHTS = {"title": 4, "content": 2, "applicability": 2, "limitations": 1,
                  "category": 1, "knowledge_kind": 1}
_EN_REQUEST_WORDS = {"please", "help", "find", "check", "inspect", "explain", "analyze", "analyse",
                     "detail", "details", "carefully", "first", "then", "finally", "how", "what", "why",
                     "the", "a", "an", "to", "of", "for", "in", "on", "and", "or", "is", "are", "can",
                     "could", "would", "should", "this", "that", "with", "my", "our", "me", "we"}
# Keep the noun 申请 intact when stripping polite prefixes such as 请先.
_ZH_REQUEST = re.compile(r"(?<!申)请(?:先|问)?|" + "|".join(sorted({"帮我", "一下", "认真", "深度", "详细", "仔细",
                        "查找", "查询", "检查", "看看", "查看", "解决", "分析", "如何", "怎么", "怎样",
                        "问题", "这个", "那个", "这些", "我们", "现在", "目前", "相关", "内容", "方法",
                        "说明", "给出", "进行", "可以", "需要", "是否", "能够", "然后", "最后"},
                       key=lambda value: (-len(value), value))))
_MAX_QUERY_TERMS = 128
_LEXICAL_CANDIDATES = 128
_MAX_RECALL_PAGES = 4
_MAX_QUERY_CHARS = 65536
_CACHE_LIMIT = 256
_CACHE_TOUCH_DISTANCE = 32
_CACHE_PRESSURE_TOUCH_DISTANCE = 8
_MATCH_POLICY_VERSION = 28
_RANK_POLICY_VERSION = 9
_RECHECK_LOOKAHEAD = 8
_RECALL_POLICY_VERSION = 1
_TOOL_FIELDS = {"exit_code", "return_code", "returncode", "is_error", "tool_response", "tool_name"}
# These transport/tool names describe how an operation was performed. Unlike a
# path or error code, sharing one does not identify the business problem.
_GENERIC_TOOL_NAMES = {"exec", "command", "exec_command", "run_command", "execute_command",
                       "run_terminal_command", "bash", "shell", "powershell", "read_file",
                       "write_file", "edit_file", "apply_patch", "write_stdin"}
_GENERIC_TOOL_NAMES |= {"functions." + name for name in _GENERIC_TOOL_NAMES}
_TOOL_USAGE_WORDS = {"use", "usage", "using", "tool", "tools", "function", "functions", "call", "calls",
                     "invoke", "invocation", "works"}
_ZH_TOOL_USAGE = re.compile(r"使用说明|使用方式|使用方法|使用|用法|工具|调用|函数")
_TOOL_FAULT_WORDS = {"error", "failed", "failure", "timeout", "permission", "denied", "output", "input",
                     "permissiondenied", "accessdenied", "timedout", "commandnotfound", "not", "found", "unavailable", "unsupported",
                     "invalid", "code", "status", "process", "exit", "signal", "terminated", "stderr", "stdout",
                     "config", "configuration", "setting", "settings", "argument", "arguments", "parameter",
                     "parameters", "option", "options", "syntax", "terminal", "session", "console",
                     "超时", "权限", "失败", "报错", "错误", "输出", "参数", "执行", "处理", "配置", "设置", "语法"}
_TOOL_FAULT_ZH = re.compile("|".join(word for word in sorted(_TOOL_FAULT_WORDS) if _CHINESE.fullmatch(word)))
_ZH_CONTEXT = re.compile("|".join(sorted({"管理员设置", "设置页面", "页面设置", "管理页面", "项目设置",
                        "当前项目", "本地项目", "项目内容", "工作流程", "执行流程", "切换模型",
                        "模型设置", "按钮样式", "主题颜色"}, key=lambda value: (-len(value), value))))


def _exact_anchors(query):
    """Keep full identifiers; fragments such as ``auth`` cannot stand for an error code."""
    result = []
    for word in _WORDS.findall(query.lower().replace("\\", "/")):
        if (_CHINESE.fullmatch(word) or word in _TOOL_FIELDS
                or re.fullmatch(r"\d+(?:\.\d+)*", word)):
            continue
        if (any(char in word for char in "_./:") or re.search(r"\d", word)
                or word.startswith("c++") or word == "c#"):
            result.append(terms(word)[0])
    result = list(dict.fromkeys(result))
    # Counts and language/version background must not veto an exact issue or
    # file identity. Explicit environment compatibility is checked separately.
    # A generic tool can be execution context for a concrete domain. Tool-only
    # questions and custom namespaces retain their complete identity gate.
    if any(anchor in _GENERIC_TOOL_NAMES for anchor in result) and _tool_background_terms(query):
        result = [anchor for anchor in result if anchor not in _GENERIC_TOOL_NAMES]
    specific = [anchor for anchor in result if _specific_anchor(anchor) or anchor in _GENERIC_TOOL_NAMES]
    return specific or result


def _specific_anchor(anchor):
    # A full path, file or error/setting identifier can locate one concrete issue.
    # Language names, a bare number or a version alone still need normal coverage.
    return anchor not in _GENERIC_TOOL_NAMES and ("_" in anchor or "/" in anchor or ":" in anchor
            or "." in anchor and not re.fullmatch(r"v?\d+(?:\.\d+)+", anchor)
            or re.fullmatch(r"(?:e|err|error)\d+[a-z0-9]*|0x[0-9a-f]+|[a-z][a-z0-9]*-\d[a-z0-9_-]*",
                            anchor) is not None)


def terms(text):
    """索引与评分共用词元；技术标识同时保留整体及其可独立检索的组件。"""
    result = []
    for word in _WORDS.findall(text.lower().replace("\\", "/")):
        if word.startswith("c++"):
            result.append("cplusplus")
            if word[3:]:
                result.append("cplusplus" + word[3:])
        elif word == "c#":
            result.append("csharp")
        elif _CHINESE.fullmatch(word):
            result.extend(word[i:i + 2] for i in range(len(word) - 1))
            result.extend(word)
        else:
            result.append(word)
            if re.search(r"[./:_-]", word):
                for component in re.split(r"[./:_-]+", word):
                    if _CHINESE.fullmatch(component):
                        result.extend(component[i:i + 2] for i in range(len(component) - 1))
                        result.extend(component)
                    elif component:
                        result.append(component)
    return list(dict.fromkeys(result))


tokenize = terms


def _tool_background_terms(query, query_terms=None):
    selected = set(query_terms if query_terms is not None else _query_terms(query)[0])
    named = _GENERIC_TOOL_NAMES.intersection(selected)
    if not named:
        return set()
    excluded = set(terms(" ".join(named))) | _TOOL_USAGE_WORDS | _EN_REQUEST_WORDS | _TOOL_FAULT_WORDS
    for segment in re.findall(r"[\u3400-\u9fff]+", query):
        if not _TOOL_FAULT_ZH.sub("", _ZH_TOOL_USAGE.sub("", segment)):
            excluded.update(match_terms(segment))
    business = {word for word in selected if len(word) > 1 and word not in excluded}
    # A lone generic timeout/permission question cannot establish another domain.
    domain = any(re.fullmatch(r"[a-z]{4,}", word) for word in business)
    return business if len(business) >= 2 or domain else set()


def _query_terms(query, anchors=()):
    # 请求修饰语不参与相关度；先保留双字和标识，再限制总量，避免单字占满预算。
    meaningful = _ZH_REQUEST.sub(" ", query[-8000:])
    selected = [word for word in match_terms(meaningful) if word not in _EN_REQUEST_WORDS]
    if any(_CHINESE.fullmatch(word) and len(word) > 1 for word in selected):
        selected = [word for word in selected if not (_CHINESE.fullmatch(word) and len(word) == 1)]
    # 技术标识通常比自然语言连接片段明确，超预算时优先保留。
    technical = [word for word in selected if not _CHINESE.fullmatch(word)]
    chinese = [word for word in selected if _CHINESE.fullmatch(word)]
    ordered = list(dict.fromkeys(technical + chinese))
    complete = list(dict.fromkeys(list(anchors) + ordered))
    preferred = list(dict.fromkeys(list(anchors) + technical))[:_MAX_QUERY_TERMS]
    remaining = _MAX_QUERY_TERMS - len(preferred)
    if len(chinese) > remaining and remaining:
        # Natural-language problems often appear after background. Keep both
        # ends while the full question remains available to phrase validation.
        head = (remaining + 1) // 2
        chinese = chinese[:head] + (chinese[-(remaining - head):] if remaining > head else [])
    keep = set((preferred + chinese)[:_MAX_QUERY_TERMS])
    return [word for word in dict.fromkeys(ordered + list(anchors)) if word in keep], meaningful, len(complete) > _MAX_QUERY_TERMS


def _named_query(text, anchors=None):
    request = named_query(text, _EN_REQUEST_WORDS | _GENERIC_TOOL_NAMES)
    if anchors is None:
        anchors = _exact_anchors(text)[:_MAX_QUERY_TERMS]
    request["specific"] = [a for a in anchors if _specific_anchor(a)]
    return request


def normalized_query_plan(query):
    """缓存和检索共享同一有效输入；短语顺序也参与自动匹配判断。"""
    # Scoring is bounded, but a forgotten error/path must never become permission
    # to inject unrelated knowledge. Scan a separate bounded original-input lane;
    # if that lane cannot represent the complete identity, only manual recall is
    # allowed. No model or larger context budget is required.
    scanned = query[:_MAX_QUERY_CHARS]
    complete_anchors = _exact_anchors(scanned)
    complete_anchors.sort(key=lambda anchor: bool("/" in anchor or "." in anchor))
    anchors = complete_anchors[:_MAX_QUERY_TERMS]
    selected, meaningful, terms_truncated = _query_terms(query, anchors)
    diagnostics = {"input_truncated": len(query) > 8000,
                   "identity_scan_complete": len(query) <= _MAX_QUERY_CHARS,
                   "identity_limit_exceeded": len(complete_anchors) > _MAX_QUERY_TERMS,
                   "terms_truncated": terms_truncated}
    automatic_safe = (diagnostics["identity_scan_complete"] and not diagnostics["identity_limit_exceeded"]
                      and (bool(anchors) or not diagnostics["input_truncated"]))
    diagnostics["automatic_safe"] = automatic_safe
    named = _named_query(scanned, anchors)
    intent = automatic_action_plan(scanned, specific=bool(named["specific"]))
    parts = preservation_parts(scanned) if automatic_safe and not terms_truncated else None
    if parts:
        # Do not add terms or relax the original identifier checks.
        request, subject, secondary = (sorted(set(selected).intersection(_query_terms(part)[0]))
                                       for part in parts)
        subject = [t for t in subject if len(t) > 1]
        secondary = [t for t in secondary if len(t) > 1]
        if request and subject and secondary:
            intent["preservation"] = {"request": request, "subject": subject, "secondary": secondary,
                                      "protect_data": data_preservation_order(scanned)}
    return {"terms": selected, "meaningful": meaningful,
            "named_query": named,
            "focused_settings": focused_settings(query, _GENERIC_TOOL_NAMES),
            "automatic_intent": intent,
            "recall_terms": recall_terms(selected, terms), "language_version": LANGUAGE_VERSION,
            "exact_anchors": anchors, "automatic_safe": automatic_safe,
            "query_diagnostics": diagnostics,
            "input_fingerprint": hashlib.sha256(query.encode("utf-8", errors="surrogatepass")).hexdigest()
                                 if any(diagnostics[key] for key in ("input_truncated", "terms_truncated")) else None,
            "match_policy_version": _MATCH_POLICY_VERSION,
            "rank_policy_version": _RANK_POLICY_VERSION,
            "recall_policy_version": _RECALL_POLICY_VERSION}


def match_terms(text):
    """Normalize meanings for scoring; stored FTS tokens stay backward compatible."""
    return terms(canonical_text(text))


def query_weights(selected):
    return {word: 2 if len(word) > 1 and _CHINESE.fullmatch(word) else 1 for word in selected}


def _index_text(body):
    parts = [body.get(field, "solution" if field == "knowledge_kind" else "")
             for field in _FIELD_WEIGHTS]
    parts.extend(body.get("metadata", {}).values())
    return " ".join(terms(" ".join(value for value in parts if isinstance(value, str))))


def _match_values(body_json, query_weights, denominator, *, _ranking=False):
    """查询覆盖优先；每个词只取最高字段权重，重复字段不能累加刷高分。"""
    body = body_json if isinstance(body_json, dict) else json.loads(body_json)
    topic = topic_body(body) if _ranking else None
    matches, topical, topic_matches, topic_positive = {}, set(), {}, set()
    positive_terms = set()
    for field, weight in _FIELD_WEIGHTS.items():
        value = body.get(field, "solution" if field == "knowledge_kind" else "")
        if isinstance(value, str):
            tokens = match_terms(value)
            if _ranking:
                topic_tokens = match_terms(topic.get(field, "solution" if field == "knowledge_kind" else ""))
                if field in {"title", "content"}:
                    positive_terms.update(topic_tokens)
                    topical.update(token for token in topic_tokens if token in query_weights)
                if field in {"title", "content", "applicability"}:
                    topic_positive.update(topic_tokens)
                for token in topic_tokens:
                    if token in query_weights:
                        topic_matches[token] = max(weight, topic_matches.get(token, 0))
            for token in tokens:
                if token in query_weights:
                    matches[token] = max(weight, matches.get(token, 0))
    values = body.get("metadata", {}).values()
    for token in match_terms(" ".join(value for value in values if isinstance(value, str))):
        if _ranking:
            topic_positive.add(token)
            if token in query_weights:
                topic_matches[token] = max(2, topic_matches.get(token, 0))
        if token in query_weights:
            matches[token] = max(2, matches.get(token, 0))
    coverage = sum(query_weights[token] for token in matches) / denominator
    field_score = sum(query_weights[token] * weight for token, weight in matches.items()) / denominator
    # 查询最多128词且权重最多2，因此相差一个词的覆盖增益始终大于字段增益。
    values = (coverage * 2048 + field_score, coverage, matches)
    if _ranking:
        # Conditions, restrictions and environment fields remain searchable,
        # but cannot make a broad mention outrank a focused explanation merely
        # by completing more of the query in contextual fields. This is ranking
        # only: the independent automatic/identifier/health gates stay intact.
        topic_coverage = sum(query_weights[token] for token in topical) / denominator
        specificity = len(topical) / max(1, len(positive_terms))
        return (*values, (topic_coverage, specificity),
                {"body": body, "topic": topic, "positive": topic_positive,
                 "topical": topical, "matches": topic_matches})
    return values


def _rank(body_json, query_weights, denominator):
    """只使用当前知识和查询，其他项目、历史条目和词频不影响排名。"""
    return _match_values(body_json, query_weights, denominator)[0]


def _positive_match_terms(body):
    body = topic_body(body)
    fields = [body.get(field, "") for field in ("title", "content", "applicability")]
    fields.extend(body.get("metadata", {}).values())
    return set(match_terms(" ".join(value for value in fields if isinstance(value, str))))


def _positive_anchors_allowed(body_json, anchors, request=None):
    if not anchors:
        return True
    body = body_json if isinstance(body_json, dict) else json.loads(body_json)
    positive = _positive_match_terms(body)
    # A restriction saying "not applicable to E_IMPORT" is not a positive
    # identity match and must not grant the sparse-query or semantic shortcut.
    return all(anchor in positive or edition_anchor(body, anchor, request) for anchor in anchors)


def _match_info(body_json, query_weights, denominator, query, *, _values=None, _anchors=None, _intent=None,
                _focus=None, _named=None):
    # 独立于 _rank，缓存命中仍生成可解释字段，但不重排已经固定的修订引用。
    values = (_match_values(body_json, query_weights, denominator, _ranking=True)
              if _values is None or len(_values) < 5 else _values)
    score, coverage, matches = values[:3]
    analysis = values[4]
    body, positive_body, positive = analysis["body"], analysis["topic"], analysis["positive"]
    positive_matches = analysis["matches"]
    positive_coverage = sum(query_weights[token] for token in positive_matches) / denominator
    preservation = (_intent or {}).get("preservation")
    if preservation and positive_coverage < 0.65:
        # A long side condition must not dilute a clear direct match. Require
        # the entire subject in the positive title/body and the usual request
        # coverage. A lone word, metadata or a restriction cannot do this.
        subject, request = preservation["subject"], preservation["request"]
        if (len(subject) >= 2 and analysis["topical"].issuperset(subject)
                and all(t in query_weights for t in request)):
            positive_coverage = sum(query_weights[t] for t in request if t in positive_matches) / sum(
                query_weights[t] for t in request)
    strong = [token for token in positive_matches if len(token) > 1]
    anchors = ([word for word in _exact_anchors(query) if word in query_weights]
               if _anchors is None else _anchors)
    exact = all(anchor in positive or edition_anchor(body, anchor, _named) for anchor in anchors)
    eligible = exact and bool(strong) and (positive_coverage >= 0.65 or any(
        _specific_anchor(anchor) for anchor in anchors))
    focus = focused_settings(query, _GENERIC_TOOL_NAMES) if _focus is None else _focus
    # A named setting/API plus an exact positive title match is a focused query.
    # English and Chinese business topics remain independent evidence. Sharing
    # just "cache" or "recovery" cannot make a setting's other domain relevant.
    named_terms = match_terms(" ".join(re.findall(r"[A-Za-z][A-Za-z0-9]*", query)))
    technical = {token for token in named_terms if token in query_weights and re.fullmatch(r"[a-z][a-z0-9]*", token)
                 and token not in _GENERIC_TOOL_NAMES | _EN_REQUEST_WORDS | _TOOL_FAULT_WORDS | _TOOL_USAGE_WORDS}
    chinese = " ".join(re.findall(r"[\u3400-\u9fff]+", _ZH_CONTEXT.sub(" ", query)))
    scope = {token for token in match_terms(_TOOL_FAULT_ZH.sub(" ", _ZH_REQUEST.sub(" ", chinese)))
             if len(token) > 1}
    scope_matched = len(scope.intersection(positive)) >= min(2, len(scope))
    focused_title = bool(focus) and set(focus) <= set(match_terms(positive_body.get("title", "")))
    if exact and focused_title and technical <= positive and scope_matched:
        eligible = True
    scope_result = solution_scope(body, _named) if _named else None
    symptom_fallback = False
    # A newly recognized report always needs current evidence, even if it
    # also contains enough literal terms to pass the normal coverage test.
    assisted = scope_result == "reported_result" or (scope_result == "named_symptom" and not eligible)
    if scope_result == "reported_result":
        eligible = False
    if (assisted and exact and not focus
            and all(anchor in _named["names"] and re.fullmatch(r"[a-z]+[0-9]+", anchor)
                    or edition_anchor(body, anchor, _named) for anchor in anchors)):
        eligible = symptom_fallback = True
    action_overlap = False
    environment_only = False
    if not eligible and strong and scope_result != "reported_result":
        # 长中文请求会降低全句覆盖；连续四字的问题短语仍可作为明确命中依据。
        positive_text = " ".join(positive_body.get(key, "") for key in ("title", "content", "applicability")
                                 if isinstance(positive_body.get(key, ""), str))
        for segment in re.findall(r"[\u3400-\u9fff]+", _ZH_CONTEXT.sub(" ", query)):
            for index in range(len(segment) - 3):
                if exact and segment[index:index + 4] in positive_text:
                    if _intent and not anchors and scope_only_phrase(positive_body, segment[index:index + 4], strong):
                        environment_only = True
                        continue
                    eligible = True
                    if _intent and not _intent.get("action_only") and not anchors:
                        action_overlap = generic_action_overlap(query, segment[index:index + 4], strong)
                    break
            if eligible:
                break
    if (not eligible and not environment_only and not anchors and not focus and _named
            and scope_result is None and reordered_issue(positive_body, _named, strong)):
        # Use the same current-evidence and ambiguity checks as other weak hits.
        eligible = symptom_fallback = True
    focus_scope_mismatch = (focused_title and not scope_matched
                            and not any(_specific_anchor(anchor) for anchor in anchors))
    if focus_scope_mismatch:
        # Candidate and work lanes may use different token weights. A shared
        # setting plus a generic word must not pass their ordinary coverage
        # threshold when its independently stated business scope is absent.
        eligible = False
    result = {"score": round(score, 6), "coverage": round(coverage, 6),
            "matched_terms": matched_labels(query, [token for token in query_weights if token in matches], terms),
            "auto_eligible": eligible}
    if not eligible and any(len(token) > 1 and token not in positive_matches for token in matches):
        result["auto_exclusion_reason"] = "topic_only_in_restrictions"
    if focus_scope_mismatch:
        result["auto_exclusion_reason"] = "setting_business_scope_mismatch"
    if environment_only and not eligible:
        result["auto_exclusion_reason"] = "topic_only_in_applicability"
    tool_names = _GENERIC_TOOL_NAMES.intersection(query_weights)
    if tool_names:
        # A split tool name can account for most of a short query's coverage.
        # Keep the existing thresholds and exact issue/Chinese phrase lanes,
        # but require positive overlap beyond the tool when a business topic is
        # present. This also remains a hard gate after semantic fusion.
        tool_terms = set(terms(" ".join(tool_names))) | _TOOL_USAGE_WORDS
        for segment in re.findall(r"[\u3400-\u9fff]+", query):
            if not _ZH_TOOL_USAGE.sub("", segment):
                tool_terms.update(match_terms(segment))
        business = {word for word in query_weights if len(word) > 1 and word not in tool_terms}
        if not business:
            result["auto_eligible"] = exact and bool(tool_names.intersection(positive))
        elif not business.intersection(positive):
            result.update(auto_eligible=False, auto_exclusion_reason="tool_business_mismatch")
        background = _tool_background_terms(query, query_weights)
        if background:
            weights = {word: query_weights[word] for word in background}
            domain = _match_info(json.dumps(positive_body), weights, sum(weights.values()), query,
                                 _anchors=anchors, _intent=_intent, _focus=focus)
            result["auto_eligible"] = domain["auto_eligible"]
            if domain["auto_eligible"]:
                # A generic transport mentioned only in restrictions cannot
                # veto an independently matched business topic. All channels
                # consume the same final eligibility and exclusion state.
                result.pop("auto_exclusion_reason", None)
            else:
                result["auto_exclusion_reason"] = "tool_context_business_mismatch"
    # A delivery verb in a longer task cannot revive unrelated status reports.
    # Review-packet comparison still needs these records for deduplication.
    if _intent:
        exclusion = automatic_state_exclusion(body, _intent, action_overlap=action_overlap)
        if (not exclusion and preservation and positive.isdisjoint(preservation["subject"])
                and not positive.isdisjoint(preservation["secondary"])
                and not (preservation["protect_data"] and any(
                    data_preservation_order(positive_body[field]) for field in ("title", "content")
                    if isinstance(positive_body.get(field), str)))):
            exclusion = "preservation_only"
        if exclusion:
            result.update(auto_eligible=False, auto_exclusion_reason=exclusion)
    if scope_result in ("subject_mismatch", "edition_mismatch"):
        result.update(auto_eligible=False, auto_exclusion_reason=scope_result)
    if symptom_fallback and result["auto_eligible"]:
        result["symptom_fallback"] = True
    if len(values) > 3:
        result["topic_coverage"] = round(values[3][0], 6)
    return result


def lexical_rows(db, project, plan, filters=None, *, page=0, diagnostics=None, max_candidates=None,
                 title_phrases=()):
    """Bound FTS recall without installing per-query SQLite functions.

    Manual queries retain the broad lane. Automatic queries that require every
    identifier only scan the AND lane: broad-only rows cannot pass the existing
    positive-identifier gate. Keep paging that lane to find healthy later rows.
    """
    filters = filters or {}
    conditions = _filter_sql(filters)
    if title_phrases:
        # A title-only fallback cannot use body-only matches. Apply that
        # condition before LIMIT so noisy bodies cannot fill the whole page.
        title = "lower(CASE WHEN json_valid(k.body) THEN json_extract(k.body,'$.title') END)"
        conditions += " AND (" + " OR ".join(f"instr({title},?)" for _ in title_phrases) + ")"
    base = ("SELECT k.* FROM knowledge_fts JOIN active a ON "
            "knowledge_fts.project=a.project AND knowledge_fts.id=a.id AND "
            "CAST(knowledge_fts.revision AS INTEGER)=a.revision JOIN knowledge k ON "
            "k.project=a.project AND k.id=a.id AND k.revision=a.revision "
            "WHERE knowledge_fts MATCH ? AND a.project=?" + conditions +
            " ORDER BY bm25(knowledge_fts),k.id LIMIT ? OFFSET ?")
    quote = lambda word: '"' + word.replace('"', '""') + '"'
    anchors = plan.get("exact_anchors", [])
    lanes = []
    if anchors:
        expression = " AND ".join(quote(word) for word in anchors)
        if title_phrases:
            # Use the existing FTS terms to narrow the title checks first.
            groups = ["(" + " AND ".join(quote(w) for w in terms(p) if len(w) > 1) + ")"
                      for p in title_phrases]
            expression += " AND (" + " OR ".join(groups) + ")"
        lanes.append((expression, _LEXICAL_CANDIDATES // 2))
    if not (anchors and plan.get("required_anchor_recall")):
        lanes.append((" OR ".join(quote(word) for word in plan["recall_terms"]),
                      _LEXICAL_CANDIDATES // 2 if anchors else _LEXICAL_CANDIDATES))
    rows = {}
    remaining = max_candidates
    for expression, maximum in lanes:
        offset = page * maximum
        if remaining is not None:
            if remaining <= 0:
                break
            maximum = min(maximum, remaining)
        if expression:
            values = (expression, project, *filters.values(), *title_phrases, maximum, offset)
            found = db.execute(base, values).fetchall()
            if remaining is not None:
                remaining -= len(found)
            if diagnostics is not None and len(found) == maximum:
                diagnostics["page_may_have_more"] = True
            for row in found:
                rows[row["id"]] = row
    return list(rows.values())


def _filter_sql(filters):
    # 字段已经过 knowledge_filters 白名单校验；值始终绑定为参数。
    conditions = []
    for field in filters:
        if field == "knowledge_kind":
            conditions.append(" AND COALESCE(CASE WHEN json_valid(k.body) THEN "
                              "json_extract(k.body,'$.knowledge_kind') END,'solution')=?")
        elif field == "category":
            conditions.append(" AND CASE WHEN json_valid(k.body) THEN json_extract(k.body,'$.category') END=?")
        else:
            conditions.append(" AND CASE WHEN json_valid(k.body) THEN json_extract(k.body,'$.metadata." + field + "') END=?")
    return "".join(conditions)


class KnowledgeIndexMixin(SemanticRetrievalMixin):
    def _store_search_cache(self, key, body, cached=None):
        """Bound cross-process cache growth and coarsen recency-only rewrites.

        The caller owns a short write transaction. Recent hits avoid rewrites;
        within 32 slots of capacity their recency tolerance narrows from 32 to
        eight insert/touch positions. Overflow evicts only the excess oldest
        rows, preserving the hot set while always leaving at most 256 entries.
        Metrics, authority validation and query results remain independent.
        """
        touch_distance = (_CACHE_PRESSURE_TOUCH_DISTANCE
                          if cached is not None and cached["cache_size"] >= _CACHE_LIMIT - _CACHE_TOUCH_DISTANCE
                          else _CACHE_TOUCH_DISTANCE)
        changed = (cached is None or cached["body"] != body
                   or cached["newest_rowid"] - cached["rowid"] >= touch_distance)
        if changed:
            self.db.execute("INSERT OR REPLACE INTO cache VALUES(?,?)", (key, body))
        if changed or cached["cache_size"] > _CACHE_LIMIT:
            size = self.db.execute("SELECT COUNT(*) FROM cache").fetchone()[0]
            if size > _CACHE_LIMIT:
                self.db.execute("DELETE FROM cache WHERE rowid IN "
                                "(SELECT rowid FROM cache ORDER BY rowid LIMIT ?)", (size - _CACHE_LIMIT,))

    def _index_knowledge(self, project, knowledge_id, revision, body):
        from .runtime import clean

        self._remove_knowledge_index(project, knowledge_id)
        inserted = self.db.execute("INSERT INTO knowledge_fts VALUES(?,?,?,?)",
                                   (project, knowledge_id, revision, _index_text(clean(body))))
        self.db.execute("INSERT INTO knowledge_index_entries VALUES(?,?,?,?)",
                        (project, knowledge_id, revision, inserted.lastrowid))

    def _remove_knowledge_index(self, project, knowledge_id):
        row = self.db.execute("SELECT fts_rowid FROM knowledge_index_entries WHERE project=? AND id=?",
                              (project, knowledge_id)).fetchone()
        if row:
            self.db.execute("DELETE FROM knowledge_fts WHERE rowid=?", (row[0],))
            self.db.execute("DELETE FROM knowledge_index_entries WHERE project=? AND id=?", (project, knowledge_id))

    def _rebuild_knowledge_index(self):
        # 调用方持有写事务，投影、版本和旧缓存同时切换。
        self.db.execute("CREATE TABLE IF NOT EXISTS knowledge_index_state "
                        "(id INTEGER PRIMARY KEY CHECK(id=1),version INTEGER NOT NULL)")
        self.db.execute("CREATE TABLE IF NOT EXISTS knowledge_index_entries "
                        "(project TEXT NOT NULL,id TEXT NOT NULL,revision INTEGER NOT NULL,"
                        "fts_rowid INTEGER NOT NULL UNIQUE,PRIMARY KEY(project,id))")
        self.db.execute("DELETE FROM knowledge_fts")
        self.db.execute("DELETE FROM knowledge_index_entries")
        rows = self.db.execute("SELECT k.project,k.id,k.revision,k.body FROM knowledge k JOIN active a "
                               "ON k.project=a.project AND k.id=a.id AND k.revision=a.revision")
        count = 0
        for row in rows:
            self._index_knowledge(row["project"], row["id"], row["revision"], json.loads(row["body"]))
            count += 1
        self.db.execute("INSERT INTO knowledge_index_state VALUES(1,?) "
                        "ON CONFLICT(id) DO UPDATE SET version=excluded.version", (INDEX_VERSION,))
        self.db.execute("DELETE FROM cache")
        return count

    def rebuild_index(self):
        if self.db.in_transaction:
            count = self._rebuild_knowledge_index()
        else:
            with self.transaction():
                count = self._rebuild_knowledge_index()
        return {"status": "rebuilt", "indexed": count, "index_version": INDEX_VERSION}

    def search(self, project, query, limit=5, filters=None, *, _automatic=False, _environment=None):
        from .runtime import ContractError, digest, encode, knowledge_filters
        from .knowledge_output import automatic_source_usable, reference_status, SCOPED_REFERENCES

        if not isinstance(query, str):
            raise ContractError("query must be a string")
        if _automatic:
            from .automatic_relevance import automatic_query_focus
            query = automatic_query_focus(query)
        limit = max(1, min(int(limit), 10))
        filters = knowledge_filters(filters)
        plan = normalized_query_plan(query)
        # An edition alias may be written as 第N版 in a declared scope. Keep
        # broad lexical recall for this case and validate the exact edition below.
        anchors = plan["exact_anchors"]
        if _automatic and plan["named_query"]["symptoms"] and plan["named_query"]["names"]:
            anchors = [a for a in anchors if not re.fullmatch(r"v[0-9]{1,6}", a)]
        recall_plan = dict(plan, exact_anchors=anchors, required_anchor_recall=bool(_automatic and anchors))
        selected, meaningful = plan["terms"], plan["meaningful"]
        if not selected or (_automatic and not plan["automatic_safe"]):
            return {"status": "no_match", "items": [], "query_diagnostics": plan["query_diagnostics"]}
        stage = (stage_focus(meaningful) if _automatic and not plan["named_query"]["specific"]
                 and not plan["query_diagnostics"]["terms_truncated"]
                 and not plan["query_diagnostics"]["input_truncated"] else None)

        # A separate "exclude v6" clause can leave a unique requested edition.
        # Keep the original query for broad recall, explanations and eligibility.
        preference = None
        if not _automatic and plan["named_query"]["editions"] and not plan["query_diagnostics"]["input_truncated"]:
            preference = plan["named_query"]
            if preference["edition_veto"] and len(preference["editions"]) > 1:
                preference = _named_query(active_solution_focus(query))

        # Prepare the one query embedding before acquiring the SQLite snapshot. Index
        # construction remains an explicit operation, never part of a prompt query.
        semantic = self._semantic_prepare(project, query)
        hybrid = semantic["vector"] is not None

        owns_snapshot = not self.db.in_transaction
        if owns_snapshot:
            self.db.execute("BEGIN")
        try:
            row = self.db.execute("SELECT generation,revocation_epoch,source_epoch FROM projects WHERE id=?", (project,)).fetchone()
            if row is None:
                raise ContractError("unknown project")
            manifest = dict(row)
            if hybrid and semantic["signature"] != self.semantic_signature(project):
                # The provider request ran without a database lock. A concurrent
                # refresh can change the vector space before this snapshot starts.
                hybrid = False
                semantic["vector"] = None
                semantic["diagnostics"].update(semantic_status="index_changed", retryable=True,
                                               retry_after_seconds=5)
            # 自动检索先有界过召回，再筛来源；来源变化必须使已筛掉的候选重新参与。
            source_epoch = manifest.pop("source_epoch")
            cache_identity = [self.semantic_signature(project), "hybrid"] if hybrid else "local-fts"
            key = digest([project, plan, limit, filters, manifest, cache_identity, INDEX_VERSION,
                          bool(_automatic), source_epoch,
                          _environment if _automatic else None])
            cached = self.db.execute("SELECT rowid,body,(SELECT MAX(rowid) FROM cache) AS newest_rowid,"
                                     "(SELECT COUNT(*) FROM cache) AS cache_size FROM cache WHERE key=?", (key,)).fetchone()
            references = None
            if cached:
                try:
                    references = json.loads(cached["body"])
                    # A cached top-k may hide a better result after a test report
                    # becomes historical without any database change.
                    if _automatic and isinstance(references, dict):
                        until = references.get("until")
                        references = (references.get("items") if isinstance(until, (int, float))
                                      and time.time() < until else None)
                    if (not isinstance(references, list) or len(references) > limit or any(
                            not isinstance(ref, dict) or set(ref) != {"knowledge_id", "revision"}
                            or not isinstance(ref["knowledge_id"], str)
                            or not isinstance(ref["revision"], int) or isinstance(ref["revision"], bool)
                            for ref in references)):
                        references = None
                except (ValueError, TypeError):
                    references = None

            conditions = _filter_sql(filters)
            weights = query_weights(selected)
            denominator = sum(weights.values())
            # 只在本次快照中复用分析结果；缓存校验、解释和语义门槛共用同一修订的词元。
            analyses = {}
            unreadable = set()
            rejected = set()
            background = set()
            def analyze(row):
                identity = (row["id"], row["revision"])
                if identity not in analyses:
                    try:
                        body = json.loads(row["body"])
                        if _automatic and not hybrid and scope_conflict(body, plan["named_query"]):
                            # Keep the row in the page and seen count. Do not tokenize
                            # the full body, consume a result slot or shorten lookahead.
                            rejected.add(identity)
                            analyses[identity] = (0, 0, {}, (0, 0))
                        else:
                            values = _match_values(body, weights, denominator, _ranking=True)
                            analyses[identity] = values
                            if stage and stage_background(stage, body, values[4]["topic"]):
                                background.add(row["id"])
                    except json.JSONDecodeError:
                        if not _automatic:
                            raise
                        unreadable.add(identity)
                        analyses[identity] = (0, 0, {}, (0, 0))
                return analyses[identity]
            semantic_matches = self._semantic_candidates(project, semantic, filters) if hybrid else {}
            rows = []
            if references is not None:
                for ref in references:
                    row = self.db.execute("SELECT k.* FROM knowledge k JOIN active a ON k.project=a.project "
                                          "AND k.id=a.id AND k.revision=a.revision WHERE k.project=? "
                                          "AND k.id=? AND k.revision=?" + conditions,
                                          (project, ref["knowledge_id"], ref["revision"], *filters.values())).fetchone()
                    if row is None or (analyze(row)[0] <= 0
                                      and row["id"] not in semantic_matches):
                        references = None
                        rows = []
                        break
                    rows.append(row)
            recall = {"pages": 0, "examined": 0, "scan_limit_reached": False}
            page_state = {}
            from_cache = references is not None
            age_boundary = time.time() - BACKGROUND_SUMMARY_AGE
            preservation = plan["automatic_intent"].get("preservation") if _automatic else None
            def primary_hits(values):
                return (len(values[4]["topical"].intersection(preservation["subject"]))
                        if preservation and len(values) > 4 else 0)

            def lexical_order(row):
                values = analyze(row)
                exact = all(anchor in values[2] for anchor in plan["exact_anchors"])
                # Break topical ties before limiting the more expensive evidence
                # lookups. Historical references still qualify on their own.
                historical = False
                if _automatic and len(values) > 4:
                    body = values[4]["body"]
                    # Fresh revisions have no known age risk until evidence is
                    # loaded. Avoid rescanning the whole lexical pool for scores.
                    until = report_expiry(body, row["created"]) if row["created"] <= age_boundary else None
                    historical = reference_status(body, report_until=until) in SCOPED_REFERENCES
                # When coverage ties, prefer the requested edition before
                # applying the limit. Keep all variants available for inspection.
                preferred = preference is not None and requested_edition(values[4]["body"], preference)
                return (row["id"] in background, -int(exact), -primary_hits(values), -values[3][0],
                        historical, -values[1], -int(preferred),
                        -values[3][1], -values[0], row["id"])
            if references is None:
                rows = lexical_rows(self.db, project, recall_plan, filters, diagnostics=page_state)
                recall["pages"] = 1
                rows.sort(key=lexical_order)
                if hybrid:
                    lexical_ranks = {row["id"]: rank for rank, row in enumerate(rows, 1)}
                    merged = {row["id"]: row for row in rows}
                    merged.update({identity: match["row"] for identity, match in semantic_matches.items()})
                    def fusion(identity):
                        return (1 / (60 + lexical_ranks[identity]) if identity in lexical_ranks else 0) + (
                            1 / (60 + semantic_matches[identity]["rank"]) if identity in semantic_matches else 0)
                    def hybrid_order(row):
                        values = analyze(row) if preservation or stage else None
                        return (row["id"] in background, -primary_hits(values) if preservation else 0,
                                -fusion(row["id"]), row["id"])
                    rows = sorted(merged.values(), key=hybrid_order)
            # 正文及来源都在同一快照读取，禁止通过 read() 跳转到刚发布的新修订。
            items = []
            deferred = []
            fallback = None
            expires = None
            lookahead_end = None
            seen = set()
            # Refill only when rejected records would otherwise crowd out useful
            # knowledge. Each query stays bounded to four FTS pages; no health
            # protection or authority row is removed to make retrieval succeed.
            while rows:
                row = rows.pop(0)
                if row["id"] in seen:
                    continue
                seen.add(row["id"])
                recall["examined"] += 1
                values = analyze(row)
                identity = (row["id"], row["revision"])
                explanation = (_match_info(row["body"], weights, denominator, meaningful, _values=values,
                                           _anchors=plan["exact_anchors"], _intent=plan["automatic_intent"],
                                           _focus=plan["focused_settings"], _named=plan["named_query"])
                               if identity not in unreadable and identity not in rejected else
                               {"score": 0, "coverage": 0, "matched_terms": [], "auto_eligible": False})
                # 分词已统一；仍过滤派生投影异常或缓存中没有任何有效词重合的引用。
                semantic_match = semantic_matches.get(row["id"])
                if explanation["score"] <= 0 and semantic_match is None:
                    explanation["auto_eligible"] = False
                if hybrid:
                    # Cached references preserve ranking; scores remain query-specific.
                    explanation.update(method="hybrid", semantic_score=round(semantic_match["score"], 6)
                        if semantic_match else None, semantic_rank=semantic_match["rank"] if semantic_match else None,
                        fusion_method="reciprocal_rank_k60", semantic_input_truncated=bool(
                            semantic_match and semantic_match["input_truncated"]))
                    if semantic_match and not explanation["auto_eligible"]:
                        explanation["auto_eligible"] = bool(
                            semantic_match["score"] >= semantic["config"]["automatic_min_similarity"]
                            and any(len(token) > 1 for token in selected))
                # All channels, including a disabled or degraded semantic provider,
                # use the same complete identifier gate. Public matched_terms is
                # bounded for display and must never decide this check.
                if (identity not in unreadable and explanation["auto_eligible"]
                        and not _positive_anchors_allowed(row["body"], plan["exact_anchors"], plan["named_query"])):
                    explanation["auto_eligible"] = False
                if not plan["automatic_safe"] or identity in unreadable:
                    explanation["auto_eligible"] = False
                # A semantic similarity shortcut must not revive an excluded
                # delivery snapshot. Manual recall still returns its evidence.
                if explanation.get("auto_exclusion_reason"):
                    explanation["auto_eligible"] = False
                if (explanation["score"] > 0 or semantic_match is not None) and (
                        not _automatic or explanation["auto_eligible"]):
                    try:
                        item = self._public(project, row)
                    except json.JSONDecodeError:
                        if not _automatic:
                            raise
                        # An unreadable record is kept for explicit inspection;
                        # it must not abort optional automatic memory delivery.
                        unreadable.add(identity)
                        item = None
                        explanation["auto_eligible"] = False
                    if item is not None and _automatic:
                        from .knowledge_applicability import automatic_applicability, automatic_version_usable
                        if not automatic_version_usable(automatic_applicability(item, _environment, query=query)):
                            explanation["auto_eligible"] = False
                    # Manual-only weak/partial matches must not outrank exact
                    # matches merely because a source needs review.
                    relevant = explanation["auto_eligible"]
                    if item is not None and not automatic_source_usable(item):
                        explanation["auto_eligible"] = False
                    if item is not None and (not _automatic or explanation["auto_eligible"]):
                        item["match"] = explanation
                        until = report_expiry(item, row["created"], evidence=item["evidence"]) if _automatic else None
                        recheck = relevant and reference_status(item, report_until=until)
                        if row["id"] in background and recheck in (None, "historical_scope"):
                            if fallback is None:
                                explanation["stage_background"] = True
                                fallback = item
                        elif recheck or (not relevant and deferred):
                            deferred.append(item)
                        else:
                            items.append(item)
                            if until is not None and (expires is None or until < expires):
                                expires = until
                if len(items) >= limit:
                    break
                # Preserve normal fast-path costs. Only search a bounded extra
                # suffix when recheck-only matches occupy a requested slot.
                if lookahead_end is None and (fallback is not None or len(items) + len(deferred) >= limit):
                    lookahead_end = recall["examined"] + _RECHECK_LOOKAHEAD
                if lookahead_end is not None and recall["examined"] >= lookahead_end:
                    break
                while not rows and _automatic and not from_cache and page_state.get("page_may_have_more"):
                    if recall["pages"] >= _MAX_RECALL_PAGES:
                        recall["scan_limit_reached"] = True
                        break
                    else:
                        page_state = {}
                        next_page = lexical_rows(self.db, project, recall_plan, filters, page=recall["pages"],
                                                 diagnostics=page_state)
                        recall["pages"] += 1
                        rows = sorted((item for item in next_page if item["id"] not in seen), key=lexical_order)
            items.extend(deferred[:limit - len(items)])
            if not items and fallback is not None:
                items.append(fallback)
            references = [{"knowledge_id": item["knowledge_id"], "revision": item["revision"]} for item in items]
            if expires is not None and len(references) == limit:
                references = {"until": expires, "items": references}
            if owns_snapshot:
                self.db.execute("COMMIT")
        except BaseException:
            if owns_snapshot and self.db.in_transaction:
                self.db.execute("ROLLBACK")
            raise

        # 先结束只读快照再写派生缓存/计数，避免 WAL 读事务升级引发 BUSY_SNAPSHOT。
        def write_derived():
            # Retryable provider failure must not cache a hybrid absence and suppress
            # recovery. Existing lexical cache may still be read safely.
            if (not semantic["diagnostics"].get("retryable") and not recall["scan_limit_reached"] and not unreadable
                    and not (semantic["diagnostics"].get("scan_truncated") and not items)):
                self._store_search_cache(key, encode(references), cached)
            self._metric(project, "search_queries")
            self._metric(project, "search_matches", int(bool(items)))

        if owns_snapshot:
            from .sqlite_policy import busy_timeout, is_busy_error
            try:
                # Optional accounting must not consume the wait reserved for
                # the authoritative display receipt that follows this read.
                with busy_timeout(self.db, 0):
                    with self.transaction():
                        write_derived()
            except sqlite3.OperationalError as exc:
                if not is_busy_error(exc):
                    raise
                # 结果已经按完整快照获得，派生缓存/计数锁竞争不能阻断检索。
        else:
            write_derived()
        result = {"status": "matched" if items else "no_match", "items": items, **manifest}
        if (plan["query_diagnostics"]["input_truncated"] or plan["query_diagnostics"]["terms_truncated"]
                or not plan["automatic_safe"]):
            result["query_diagnostics"] = plan["query_diagnostics"]
        if unreadable:
            recall["unreadable_records"] = len(unreadable)
        if recall["pages"] > 1 or recall["scan_limit_reached"] or unreadable:
            result["recall_diagnostics"] = recall
        if semantic["config"]["enabled"]:
            result["retrieval"] = semantic["diagnostics"]
        return result
