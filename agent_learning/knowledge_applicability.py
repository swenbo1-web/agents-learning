"""Conservative project-version checks from bounded local manifests; no model calls."""
from __future__ import annotations

import json
from pathlib import Path
import re


_VERSION = r"[0-9]+\.[0-9]+(?:\.[0-9]+)?(?:-[a-zA-Z0-9.-]+)?"
_AFTER = re.compile(r"\s*(?:\+|\.\*|\.x\b|以上|或|及|和|or\b|and\b|onward|through|至|到|[~^<>]|[,，、/|]\s*v?\d)", re.I)
_HISTORICAL = re.compile(r"历史快照|文档快照|旧版快照|historical snapshot|old snapshot|document snapshot", re.I)


def _name(value):
    return value.casefold().replace("_", "-")


def project_environment(workspace):
    if workspace is None:
        return {}
    root = Path(workspace).resolve()
    versions, names = set(), {_name(root.name)}
    for relative in (".codex-plugin/plugin.json", "package.json", "pyproject.toml", "Cargo.toml"):
        path = root / relative
        try:
            if not path.resolve().is_relative_to(root) or path.stat().st_size > 65536:
                continue
            with path.open("rb") as stream:
                raw = stream.read(65537)
            if len(raw) > 65536:
                continue
            text = raw.decode("utf-8-sig")
            if path.suffix == ".json":
                data = json.loads(text)
            else:
                from .manifest_versions import toml_fields
                data = toml_fields(text, "project" if path.name == "pyproject.toml" else "package")
            if not isinstance(data, dict):
                continue
            name, version = data.get("name"), data.get("version")
            if isinstance(name, str) and 1 <= len(name) <= 120:
                names.add(_name(name))
            if isinstance(version, str) and re.fullmatch("v?" + _VERSION, version):
                versions.add(version.removeprefix("v"))
        except (OSError, UnicodeError, ValueError, RecursionError):
            continue
    # Conflicting root manifests can describe a monorepo. Do not guess which
    # component a generic project note belongs to.
    return {"project_version": next(iter(versions)), "project_names": sorted(names)} if len(versions) == 1 else {}


def _versions(text, pattern):
    values = []
    for match in re.finditer(pattern + r"\s*[:：=、,，`\"'（( ]*v?(" + _VERSION + r")(?![a-zA-Z0-9]|\.\d)", text, re.I):
        numeric_range = re.search(r"-\d+\.\d+", match[1])
        tail = text[match.end():].lstrip(" `\"'）)")
        if not numeric_range and not _AFTER.match(tail) and not re.match(r"\s*[-–—]\s*v?\d", tail):
            values.append(match[1])
    return values


def _manifest_applicability(item, environment):
    current = environment.get("project_version") if environment else None
    if not current:
        return {"status": "unknown"}
    names = environment["project_names"]
    metadata = item.get("metadata", {})
    declared = []
    if _name(str(metadata.get("tool", ""))) in names:
        version = metadata.get("tool_version", "")
        if isinstance(version, str) and re.fullmatch("v?" + _VERSION, version):
            declared.append(version.removeprefix("v"))
    if item.get("category") == "project":
        conditions = "\n".join(str(item.get(key, "")) for key in ("applicability", "limitations"))
        declared += _versions(conditions, r"(?:项目版本|project\s+version|插件版本|plugin\s+version)")
        text = "\n".join(str(item.get(key, "")) for key in ("title", "content", "applicability", "limitations"))
        normalized = _name(text)
        named = any(re.search(r"(?<![a-z0-9_-])" + re.escape(name) + r"(?![a-z0-9_-])", normalized)
                    for name in names if len(name) >= 3)
        if named and _HISTORICAL.search(str(item.get("limitations", ""))):
            declared += _versions(text, r"(?:兼容基线[\s\S]{0,80}?(?:版本|version)|compatibility\s+baseline[\s\S]{0,80}?version)")
    if not declared:
        return {"status": "unknown"}
    def matches(version):
        # A two-component declaration covers patches in that minor line.
        return version == current or (version.count(".") == 1 and current.startswith(version + "."))
    return {"status": "compatible" if any(matches(value) for value in declared) else "incompatible",
            "reason": "project_version", "current_version": current,
            "declared_versions": sorted(set(declared))[:8]}


# This is a small declaration grammar, not a prose/version-age classifier. The
# complete bounded input is checked so an unseen exception cannot be cut off.
_TEXT_LIMIT = 32768
_LINE_LIMIT = 256
_VERSION_TOKEN = re.compile(r"(?<![a-zA-Z0-9_.])v?(" + _VERSION + r")(?![a-zA-Z0-9_]|\.\d)", re.I)
_VERSION_LIKE = re.compile(r"v?\d+\.\d+", re.I)
_LABELS = {
    "适用条件": "applies", "适用范围": "applies", "适用版本": "applies",
    "applicability": "applies", "applicable versions": "applies",
    "限制": "limits", "limitations": "limits",
    "排除版本": "excludes", "不适用版本": "excludes", "exclusions": "excludes",
}
_LABEL = re.compile(r"^(" + "|".join(re.escape(label) for label in _LABELS) + r")\s*[:：]\s*(.*)$", re.I)
_NARRATIVE_HEADING = re.compile(
    r"^(?:历史(?:讨论|说明|记录|版本)?|引用|示例|代码|修复(?:说明|描述)|"
    r"history|historical (?:discussion|note)|quotation|quote|example|code|fix description)\s*(?:[:：]|$)", re.I)
_NARRATIVE_TITLE = re.compile(
    r"历史讨论|历史引用|引用示例|代码示例|修复说明|修复描述|"
    r"(?<![a-z0-9_.-])(?:history|historical|quotation|example|code sample|fix description)(?![a-z0-9_.-])", re.I)
_POSITIVE_PREFIX = re.compile(
    r"^(?:仅适用于|仅适用|只适用于|仅限于|仅限|仅|"
    r"only applicable to\b|only applies to\b|only for\b|only\b|"
    r"applies only to\b|applicable only to\b)\s*", re.I)
_NEGATIVE_PREFIX = re.compile(
    r"^(?:不适用于|不适用|排除|not applicable to\b|not applicable for\b|"
    r"not for\b|excludes?\b|excluded\b)\s*", re.I)
_QUERY_ONLY = re.compile(
    r"^(?:请\s*|please\s+)?(?:(?:use\s+only|only\s+(?:use|for|consider)|only)\b|"
    r"(?:仅|只)(?:使用|查阅|考虑|查看|讨论|看|研究|适用(?:于)?|限(?:于)?)?)\s*", re.I)
_QUERY_EXCLUDE = re.compile(
    r"^(?:请\s*|please\s+)?(?:ignor(?:e|ing)\b|exclud(?:e|ing)\b|not\b(?!\s+only\b)|"
    r"(?:do\s+not|don't)\s+(?:use|consider)\b|忽略|排除|而非|不是(?=当前|现用)|不(?:要)?(?:使用|考虑|看))\s*", re.I)
_QUERY_QUALIFIER = re.compile(r"^(?:(?:the|old|older|obsolete|legacy|current|installed|deployed)\b\s*|"
                              r"(?:旧版|老版|过时|历史|当前|现用|已安装|已部署)(?:的)?\s*)+", re.I)
_QUERY_HERE = re.compile(r"\b(?:current|installed|deployed)\b|当前|现用|已安装|已部署", re.I)
_QUERY_COMPARE = re.compile(r"\b(?:compar(?:e|ison)|versus|vs\.?|difference|upgrad(?:e|ing)|migrat(?:e|ion)|downgrade)\b|"
                            r"对比|比较|差异|区别|升级|迁移|降级", re.I)
_QUERY_HISTORICAL = re.compile(r"\b(?:historical|history|archive(?:d)?|retrospective)\b|历史|考古|回溯|回顾|归档", re.I)
_QUERY_INQUIRY = re.compile(r"\b(?:how|what|why|which|explain|describe|review|look up)\b|如何|怎么|为什么|是什么|解释|查看|查阅|回顾", re.I)
_QUERY_ACTION = re.compile(r"\b(?:install|deploy|run|execute|apply|change|replace|implement|fix)\b|"
                           r"\b(?:how\s+(?:to|do i|should i)|can\s+i)\s+use\b|安装|部署|执行|运行|实施|修复|替换|改动", re.I)
_QUERY_CLAUSE = re.compile(r"[()（）,;:：，；、。!?！？\r\n]|\.\s+")
_QUERY_QUOTED = re.compile(r"[`\"‘“”’]|(?<!\w)'|'(?!\w)|(?m:^[ \t]{0,3}>|^ {4}|^\t)")
_QUOTED_VERSION = re.compile(r"(?P<quote>[`\"'])(?P<version>v?" + _VERSION + r")(?P=quote)", re.I)
_QUOTED_ERROR_ID = re.compile(r"`E_[A-Za-z0-9][A-Za-z0-9_]{1,79}`")
_SCOPE_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})(.*)")
_SCOPE_QUOTE = re.compile(r" {0,3}>")


def _subject(value):
    value = value.strip()
    if not value:
        return None
    if re.fullmatch(r"项目(?:版本)?|插件(?:版本)?|project(?:\s+version)?|plugin(?:\s+version)?", value, re.I):
        return "@project"
    value = re.sub(r"^(?:工具\s*[:：]?\s*|tool\s*[:：]?\s+)", "", value, flags=re.I)
    value = re.sub(r"\s*(?:版本|\bversion)$", "", value, flags=re.I).strip()
    return _name(value) if re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_.-]{1,119}", value) else False


def _version_clause(text, label):
    text = text.strip().rstrip("。.;；！!").strip()
    versions = list(_VERSION_TOKEN.finditer(text))
    if len(versions) != 1 or len(versions[0][1]) > 64:
        return None
    match = versions[0]
    version = match[1]
    if re.search(r"-v?\d+\.\d+", version, re.I):
        return None
    before, after = text[:match.start()].strip(), text[match.end():].strip()
    sign = None
    if re.fullmatch(r"不适用|(?:is\s+)?not applicable", after, re.I):
        sign = -1
    elif not after and (prefix := _NEGATIVE_PREFIX.match(before)):
        sign, before = -1, before[prefix.end():]
    elif not after and (prefix := _POSITIVE_PREFIX.match(before)):
        sign, before = 1, before[prefix.end():]
    elif re.fullmatch(r"only", after, re.I):
        sign = 1
    elif not after and label in {"applies", "excludes"}:
        sign = -1 if label == "excludes" else 1
    if sign is None:
        return None
    subject = _subject(before)
    return (subject, version, sign) if subject is not False else None


def _declarations(item):
    """Return only whole labeled clauses; code, quotations and prose stay data."""
    fields = [item.get(key, "") for key in ("title", "content", "applicability", "limitations")]
    if any(not isinstance(value, str) for value in fields) or sum(map(len, fields)) > _TEXT_LIMIT:
        return [], True
    if item.get("content_complete") is False or item.get("truncated") is True:
        return [], True
    raw_clauses, guarded = [], bool(_NARRATIVE_TITLE.search(item.get("title", "")))
    for key, kind in (("applicability", "applies"), ("limitations", "limits")):
        value = item.get(key, "")
        if value.strip():
            for line in value.splitlines():
                if line.strip():
                    labeled = _LABEL.fullmatch(line.strip())
                    raw_clauses.append((_LABELS[labeled[1].casefold()], labeled[2]) if labeled else (kind, line))
    lines = item.get("content", "").splitlines()
    if len(lines) > _LINE_LIMIT or len(raw_clauses) > _LINE_LIMIT:
        return [], True
    fence, section = None, None
    for raw in lines:
        line = raw.strip()
        if line.startswith(("```", "~~~")):
            marker = line[:3]
            fence = None if fence == marker else marker if fence is None else fence
            section = None
            continue
        if fence or raw.startswith(("    ", "\t")) or line.startswith(">") or not line:
            continue
        heading = re.match(r"^#{1,6}\s+(.+?)\s*#*$", line)
        text = heading[1].strip() if heading else line
        if _NARRATIVE_HEADING.match(text):
            guarded = True
        labeled = _LABEL.fullmatch(text)
        if labeled:
            kind, payload = _LABELS[labeled[1].casefold()], labeled[2]
            section = kind if not payload else None
            if payload:
                raw_clauses.append((kind, payload))
        elif text.casefold() in _LABELS and heading:
            section = _LABELS[text.casefold()]
        elif heading or re.match(r"^[^:：]{1,40}[:：]", text):
            section = None
        elif section:
            raw_clauses.append((section, text))
    if len(raw_clauses) > _LINE_LIMIT:
        return [], True
    declarations, ambiguous = [], False
    for label, clause in raw_clauses[:_LINE_LIMIT]:
        # A separate article condition need not make a complete version
        # declaration ambiguous. Do not split a quoted or code fragment.
        parts = re.split(r"[;；]", clause) if not any(mark in clause for mark in ('"', "'", "`")) else (clause,)
        for part in parts:
            if not _VERSION_LIKE.search(part):
                continue
            parsed = _version_clause(part, label)
            if parsed is None:
                ambiguous = True
            else:
                declarations.append(parsed)
    return declarations, ambiguous or (guarded and bool(declarations))


def _query_name(before):
    named = re.search(r"(?<![a-zA-Z0-9_./-])([a-zA-Z][a-zA-Z0-9_.-]{1,119})(?:\s+(?:version|版本))?\s*$", before, re.I)
    if not named:
        return None
    name = _name(named[1])
    if name in {"version", "project", "plugin", "only", "from", "to", "at", "in", "for", "the", "current",
                "installed", "deployed", "old", "older", "legacy", "obsolete", "not", "ignore", "exclude"}:
        return None
    return name


def _query_clause(query, match):
    prefix = query[:match.start()]
    before = _QUERY_CLAUSE.split(prefix)[-1].strip()
    tail = query[match.end():]
    negative = _QUERY_EXCLUDE.match(before)
    positive = _QUERY_ONLY.match(before)
    if negative:
        qualifier = before[negative.end():]
        name = _subject(_QUERY_QUALIFIER.sub("", qualifier))
        if name is not False:
            return name, "exclude", bool(_QUERY_HERE.search(qualifier))
        return _query_name(before), "unresolved", False
    if re.match(r"^(?:not\s+only\b|不只|不仅|不局限于)", before, re.I):
        return _query_name(before), "unresolved", False
    if positive or re.match(r"\s*(?:only\b|仅限)", tail, re.I):
        name = _subject(before[positive.end():] if positive else re.sub(r"^for\s+", "", before, flags=re.I))
        # Parenthetical exclusions carry scope, but an apparent positive
        # inside parentheses may belong to an outer negation or quotation.
        if name is not False and prefix.rfind("(") <= prefix.rfind(")") and prefix.rfind("（") <= prefix.rfind("）"):
            return name, "only", False
        return _query_name(before), "unresolved", False
    return _query_name(before), "plain", False


def _version_request_prose(query):
    """Fence and quote contents can inform recall, but cannot set its scope."""
    if not any(marker in query for marker in ("```", "~~~", ">")):
        return query, True
    prose, opening, quoted = [], None, False
    for line in query.splitlines():
        fence = _SCOPE_FENCE.fullmatch(line)
        if opening:
            if fence and fence[1][0] == opening[0] and len(fence[1]) >= len(opening) and not fence[2].strip():
                opening = None
                prose.append("")
        elif _SCOPE_QUOTE.match(line):
            quoted = True
        elif quoted:
            # An unmarked line in the same paragraph may continue a quote.
            if not line.strip():
                quoted = False
                prose.append("")
        elif fence and not (fence[1][0] == "`" and "`" in fence[2]):
            opening = fence[1]
        else:
            prose.append(line)
    return "\n".join(prose), opening is None


def _query_scope(query, names, current):
    """Recognize only a single positive version and separate explicit exclusions."""
    if not isinstance(query, str) or len(query) > 65536:
        return None, False, False, set()
    query, closed = _version_request_prose(query)
    if len(query) > 4096:
        return None, False, False, set()
    # A quoted version literal is still a version. A quoted clause, code
    # sample or narrative section cannot establish the user's version scope.
    query = _QUOTED_VERSION.sub(r"\g<version>", query)
    query = _QUOTED_ERROR_ID.sub(" ", query)
    if _QUERY_QUOTED.search(query) or any(_NARRATIVE_HEADING.match(line.strip()) for line in query.splitlines()):
        return None, False, False, set()
    versions = list(_VERSION_TOKEN.finditer(query))
    if not versions:
        return None, False, False, set()
    if len(versions) > 8:
        return None, True, False, {name for name in names if _mentions(query, name)}
    clauses = [_query_clause(query, match) for match in versions]
    subjects = {name for name, _, _ in clauses if name and name != "@project"}
    if any(name == "@project" for name, _, _ in clauses):
        subjects.update(names)
    plain = sum(kind == "plain" for _, kind, _ in clauses)
    if not closed:
        return None, plain < len(versions), False, subjects
    compares_installed = bool(current and subjects & names and _QUERY_HERE.search(query))
    if _QUERY_COMPARE.search(query) and plain and (len(versions) > 1 or compares_installed):
        return None, True, False, subjects or names
    if any(len(match[1]) > 64 or re.search(r"-v?\d+\.\d+", match[1], re.I)
           or _AFTER.match(query[match.end():])
           for match in versions):
        return None, len(versions) > 1 or not plain, False, subjects
    if len(versions) == 1 and plain:
        name = _query_name(query[:versions[0].start()])
        historical = bool(name and _QUERY_HISTORICAL.search(query) and _QUERY_INQUIRY.search(query)
                          and not _QUERY_ACTION.search(query))
        return (name, versions[0][1]) if name else None, historical, historical, subjects
    positives = [(name, match[1]) for (name, kind, _), match in zip(clauses, versions) if kind == "only"]
    negatives = [(name, match[1], local) for (name, kind, local), match in zip(clauses, versions) if kind == "exclude"]
    if not positives and current and len(negatives) == len(versions) and len(subjects & names) == 1:
        # An exclusion can use the installed project's known positive version.
        name = next(iter(subjects & names))
        if not any(subject in {None, "@project", name} and _version_matches(version, current)
                   for subject, version, _ in negatives):
            return (name, current), True, False, subjects
    if len(positives) != 1 or len(positives) + len(negatives) != len(versions):
        return None, True, False, subjects
    name, version = positives[0]
    if name == "@project" or not name:
        if len(names) != 1:
            return None, True, False, subjects or names
        name = next(iter(names))
    if any(excluded_subject in {None, "@project", name} and _version_matches(excluded, version)
           for excluded_subject, excluded, _ in negatives):
        return None, True, False, subjects or {name}
    local_excluded = bool(current and name in names and any(
        excluded_subject in {None, "@project", name} and local and _version_matches(excluded, current)
        for excluded_subject, excluded, local in negatives))
    historical = bool(not _QUERY_ACTION.search(query) and _QUERY_INQUIRY.search(query)
                      and (_QUERY_HISTORICAL.search(query) or local_excluded))
    return (name, version), True, historical, subjects | {name}


def _mentions(text, subject):
    return bool(re.search(r"(?<![a-z0-9_.-])" + re.escape(subject) + r"(?![a-z0-9_.-])", _name(text)))


def _item_subject(item, subject):
    if _mentions(str(item.get("title", "")), subject):
        return True
    # A labeled conclusion may identify an otherwise generically titled work
    # record. A mention later in unrelated prose does not identify its subject.
    conclusions, fence = [], None
    for raw in str(item.get("content", "")).splitlines():
        line = raw.strip()
        if line.startswith(("```", "~~~")):
            marker = line[:3]
            fence = None if fence == marker else marker if fence is None else fence
            continue
        if fence or raw.startswith(("    ", "\t")) or line.startswith(">"):
            continue
        labeled = re.match(r"^(?:结论|conclusion)\s*[:：]\s*(.*)$", line, re.I)
        if labeled:
            conclusions.append(_name(labeled[1]))
    if len(conclusions) != 1:
        return False
    named = re.match(re.escape(subject) + r"(?![a-z0-9_.-])", conclusions[0])
    return bool(named and not re.match(r"\s*(?:与|和|及|[+/&、,，]|(?:and|vs|versus)\b)", conclusions[0][named.end():], re.I))


def _version_matches(declared, current):
    return declared == current or (declared.count(".") == 1 and current.startswith(declared + "."))


def _unclear_scope(withhold=False):
    if withhold:
        return {"status": "unknown", "reason": "explicit_version_unresolved", "automatic_withhold": True}
    return {"status": "unknown"}


def _in_scope(item, subjects, query_subjects, names):
    if subjects:
        return bool(subjects & query_subjects or "@project" in subjects and query_subjects & names)
    tool = _name(str(item.get("metadata", {}).get("tool", "")))
    return tool in query_subjects or (not tool and any(_item_subject(item, name) for name in query_subjects))


def _explicit_applicability(item, environment, query):
    declarations, ambiguous = _declarations(item)
    if not declarations and not ambiguous:
        return None
    names = set(environment.get("project_names", ()))
    current = environment.get("project_version")
    target, strict, historical, query_subjects = _query_scope(query, names, current)
    subjects = {subject for subject, _, _ in declarations if subject is not None}
    withhold = strict and _in_scope(item, subjects, query_subjects, names)
    if ambiguous or not isinstance(query, str) or not target and (strict or len(query) > 4096):
        return _unclear_scope(withhold)
    if target and target[0] in names and current and target[1] != current:
        if historical:
            current = target[1]
        elif strict and _version_matches(target[1], current):
            target = (target[0], current)
        else:
            return _unclear_scope(withhold)
    tool = _name(str(item.get("metadata", {}).get("tool", "")))
    generic_target = target if target and (tool == target[0] or _item_subject(item, target[0])) else None
    if re.search(r"与|和|及|[+/&]|\b(?:and|vs|versus)\b", str(item.get("title", "")), re.I):
        generic_target = None
    if tool and generic_target and tool != generic_target[0]:
        generic_target = None
    if (not generic_target and item.get("category") == "project" and current and
            (not target or target[0] in names) and (not tool or tool in names) and
            any(_item_subject(item, name) for name in names)):
        generic_target = ("@project", current)
    comparisons = []
    for subject, version, sign in declarations:
        if subject is None:
            if not generic_target or subjects - {generic_target[0]}:
                return _unclear_scope(withhold)
            subject, actual = generic_target
        elif subject == "@project":
            if not current or item.get("category") != "project" or (target and target[0] not in names):
                return _unclear_scope(withhold)
            actual = current
        elif target and subject == target[0]:
            actual = target[1]
        elif subject in names and current:
            actual = current
        else:
            return _unclear_scope(withhold)
        comparisons.append((subject, actual, version, sign))
    if len({(subject, actual) for subject, actual, _, _ in comparisons}) != 1:
        return _unclear_scope(withhold)
    positives = [version for _, actual, version, sign in comparisons if sign == 1]
    excluded = any(sign == -1 and _version_matches(version, actual) for _, actual, version, sign in comparisons)
    applies = any(_version_matches(version, actual) for version in positives)
    if (applies and excluded) or (not positives and not excluded):
        return _unclear_scope(withhold and applies and excluded)
    return {"status": "compatible" if applies else "incompatible", "reason": "explicit_version",
            "current_version": comparisons[0][1], "version_subject": comparisons[0][0],
            "declared_versions": sorted({version for _, _, version, _ in comparisons})[:8]}


def automatic_applicability(item, environment, query=""):
    environment = environment or {}
    explicit = _explicit_applicability(item, environment, query)
    if explicit is not None:
        return explicit
    names = set(environment.get("project_names", ()))
    current = environment.get("project_version")
    result = _manifest_applicability(item, environment)
    target, strict, historical, query_subjects = _query_scope(query, names, current)
    if result["status"] == "unknown" or not strict or not query_subjects & names:
        return result
    if not target:
        return _unclear_scope(True)
    if target[0] not in names or _version_matches(target[1], current):
        return result
    if historical:
        return _manifest_applicability(item, {**environment, "project_version": target[1]})
    return _unclear_scope(True)


def automatic_version_usable(result):
    """Keep ordinary unknowns usable and withhold unresolved explicit constraints."""
    return result["status"] != "incompatible" and not result.get("automatic_withhold", False)
