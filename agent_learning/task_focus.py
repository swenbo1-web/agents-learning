"""Title-only local references for an explicit main task and prior stage.

Strict search owns the complete goal. This path never changes that request,
generates a semantic query, or supplies a recipe for execution.
"""
from __future__ import annotations

import json
import re
import sqlite3
from typing import NamedTuple

from . import knowledge_index as index
from .automatic_relevance import report_expiry, reusable_guidance, single_stage, task_phrases
from .knowledge_applicability import automatic_applicability, automatic_version_usable
from .knowledge_output import automatic_source_usable, reference_status
from .knowledge_topics import topic_body
from .solution_scope import scope_conflict
from .work_files import file_observation_state, knowledge_file_observation


class Focus(NamedTuple):
    primary: str
    boundary: str
    objective: str
    phrases: tuple[str, ...]


# Recognize a positive assignment followed by one independent no-edit clause.
# Never infer a topic by removing negative words from arbitrary user prose.
_RESOURCE = r"(?:主线|主分支|默认配置|正式环境|生产环境|部署|用户原件)"
_SEPARATOR = r"\s*[、和或]\s*"
_GOAL = re.compile(
    r"(?P<objective>(?:优化|改进|调整|只改|推进|研究|延续|从|optimize |improve )\s*(?P<primary>[a-z]\d{1,3})"
    r"(?P<detail>.+?))[，,。.;；]\s*(?:限定(?:原|当前)?(?:隔离)?(?:研究|实验)?分支[，,]\s*)?"
    r"(?:不改动?|不修改|不要修改|禁止修改|不得修改|do not modify )\s*"
    rf"(?:{_RESOURCE}{_SEPARATOR})*(?P<boundary>[a-z]\d{{1,3}})(?:{_SEPARATOR}{_RESOURCE})*"
    r"(?:[，,]不公开[\u3400-\u9fff]{1,12})?[。.]?")
_AMBIGUOUS = re.compile(r"[?？!！：:\n]|兼容|依赖|比较|对比|排查|报错|如果|除非|为什么|不改|不能|"
                        r"\b(?:compare|compatibility|dependency|unless|if|why)\b")


def _stage_subject(detail):
    clause = re.split(r"[，,。.;；\n]", detail, maxsplit=1)[0]
    return re.sub(r"^(?:研究|验证|分析|测试)(?:可复核的)?", "", clause)


def _bounded_goal(goal, plan):
    if (len(goal) > 512 or not plan["automatic_safe"]
            or plan["query_diagnostics"]["terms_truncated"] or plan["focused_settings"]):
        return False
    named = plan["named_query"]
    return not any(named[key] for key in ("specific", "diagnosis", "editions", "symptoms", "quoted", "dismissed"))


def task_focus(goal, plan):
    if len(plan["exact_anchors"]) != 2 or not _bounded_goal(goal, plan):
        return None
    match = _GOAL.fullmatch(goal.lower())
    if not match or _AMBIGUOUS.search(match["objective"]):
        return None
    primary, boundary = match["primary"], match["boundary"]
    if (primary[0] != boundary[0] or primary[0] in "ev" or plan["exact_anchors"] != [primary, boundary]
            or re.search(rf"(?<![a-z0-9]){boundary}(?![a-z0-9])", match["objective"])):
        return None
    stage = single_stage(match["objective"])
    if stage and not goal.startswith("从"):
        phrases = task_phrases(_stage_subject(stage[1]))
    else:
        phrases = task_phrases(match["detail"], from_baseline=goal.startswith("从"))
    if phrases:
        return Focus(primary, boundary, match["objective"], phrases)


class StageTransition(NamedTuple):
    previous: int
    primary: str
    phrases: tuple[str, ...]
    pair: tuple[str, ...]

    def matches(self, body):
        topic = topic_body({"title": body["title"], "content": body["summary"]})
        stage = single_stage(topic["title"])
        if (not stage or stage[0] != self.previous
                or not re.search(rf"(?<![a-z0-9_./]){self.primary}(?![a-z0-9_./])", topic["title"].lower())):
            return False
        text = topic["content"].casefold()
        if any(phrase in text for phrase in self.phrases):
            return True
        # A sparse delivery can name two independent subjects in separate
        # clauses. Never accept two fragments of the same word as two topics.
        return bool(self.pair and all(part[:2] in text or part[2:] in text for part in self.pair))


def stage_transition(goal, plan, focus):
    """Identify the subject of a named next stage without changing strict search."""
    if focus:
        objective, primary = focus.objective, focus.primary
    else:
        if len(plan["exact_anchors"]) != 1 or not _bounded_goal(goal, plan) or _AMBIGUOUS.search(goal):
            return None
        primary = plan["exact_anchors"][0]
        if (not re.fullmatch(r"[a-z]\d{1,3}", primary) or primary[0] in "ev"
                or not re.match(rf"^(?:研究|延续|推进|优化|继续)?\s*{primary}(?![a-z0-9_./])", goal.lower())):
            return None
        objective = goal
    stage = single_stage(objective)
    if stage and stage[0] > 1:
        subject = _stage_subject(stage[1])
        phrases = task_phrases(subject)
        if phrases:
            pair = re.fullmatch(r"([\u3400-\u9fff]{4})[与和及]([\u3400-\u9fff]{4})", subject)
            parts = pair.groups() if pair and all(part in phrases for part in pair.groups()) else ()
            if parts and {parts[0][:2], parts[0][2:]} & {parts[1][:2], parts[1][2:]}:
                parts = ()
            return StageTransition(stage[0] - 1, primary, phrases, parts)


def _hits(text, focus):
    text = text.casefold()
    return sum(bool(re.search(rf"\b{phrase}\b", text)) if phrase.isascii() else phrase in text
               for phrase in focus.phrases)


def _rank(body, focus, plan):
    if (not isinstance(body, dict) or body.get("knowledge_kind") != "fact"
            or not 0 < len(body["title"]) <= 100 or reusable_guidance(body["title"], body["title"])):
        return None
    # A reference with no preview has to be intelligible by its title.
    # Exclusions cannot establish relevance, but still identify dependencies.
    topic = topic_body(body)
    title = _hits(topic["title"], focus)
    if (not title or not topic["content"].strip()
            or not re.search(rf"(?<![a-z0-9_./]){focus.primary}(?![a-z0-9_./])", topic["title"].lower())
            or any(re.search(rf"(?<![a-z0-9]){focus.boundary}(?![a-z0-9])", body.get(k, ""), re.I)
                   for k in ("title", "content", "applicability", "limitations"))):
        return None
    weights = index.query_weights(plan["terms"])
    match = index._match_info(body, weights, sum(weights.values()), plan["meaningful"],
                                _anchors=plan["exact_anchors"], _intent=plan["automatic_intent"],
                                _focus=plan["focused_settings"], _named=plan["named_query"])
    if match["auto_eligible"] and not match.get("auto_exclusion_reason") and not match.get("symptom_fallback"):
        # Only the title will be visible. Prefer a title which also names the
        # requested metric over a body that happens to quote the whole goal.
        title_score = sum(weights.get(word, 0) for word in index.match_terms(topic["title"]))
        return title, title_score, match["score"]


def propose(runtime, project, focus, strict, filters, cached=None):
    """One small FTS page outside the writer. Replays can only recheck the same ID."""
    if len(strict) >= 3 or any(_hits(topic_body(item)["title"], focus) for item in strict):
        return None
    plan = index.normalized_query_plan(focus.objective)
    if plan["exact_anchors"] != [focus.primary]:
        return None
    if cached:
        item = runtime.read(project, cached["knowledge_id"])
        if (item["revision"] == cached["revision"] and _rank(item, focus, plan)
                and all(item["metadata"].get(k) == v for k, v in filters.items())):
            return item
        return None
    rows = index.lexical_rows(runtime.db, project, dict(plan, required_anchor_recall=True),
                              {"knowledge_kind": "fact", **filters}, title_phrases=focus.phrases, max_candidates=8)
    ranked = []
    for row in rows:
        rank = _rank(json.loads(row["body"]), focus, plan)
        if rank:
            ranked.append((rank, row["id"], row["revision"]))
    if ranked:
        _, identity, revision = max(ranked)
        item = runtime.read(project, identity)
        if item["revision"] == revision:
            return item


def _checked_files(runtime, project, item, manifest, query, request, environment, workspace):
    """Recheck active publication, evidence, checkout and versions in the delivery transaction."""
    if not automatic_source_usable(item) or scope_conflict(item, request):
        return None
    row = runtime.db.execute(
        "SELECT k.created,p.generation,p.revocation_epoch,p.source_epoch,COALESCE(v.version,0) AS version "
        "FROM knowledge k JOIN active a USING(project,id,revision) JOIN projects p ON p.id=k.project "
        "LEFT JOIN knowledge_source_versions v ON v.project=k.project AND v.knowledge_id=k.id AND v.revision=k.revision "
        "WHERE k.project=? AND k.id=? AND k.revision=?",
        (project, item["knowledge_id"], item["revision"])).fetchone()
    if (not row or any(row[k] != v for k, v in manifest.items()) or row["version"] != item["source_version"]
            or not automatic_version_usable(automatic_applicability(item, environment, query=query))):
        return None
    observation = knowledge_file_observation(runtime, project, item, workspace)
    until = report_expiry(item, row["created"], evidence=item["evidence"])
    if reference_status({**item, **file_observation_state(observation)}, report_until=until):
        return None
    return {f"{item['knowledge_id']}@{item['revision']}": observation}


def deliver(runtime, project, conversation, item, manifest, query, request, environment, workspace,
            dedup, visible, available):
    """Only a complete, distinct index earns a receipt. Do not evict any earlier output."""
    from .runtime import ContractError, encode
    try:
        card = {key: item[key] for key in ("knowledge_id", "revision", "title", "source_health",
                                           "knowledge_tier", "validation_level", "maturity")}
        card.update(read_required=True, summary_only=True, reference_role="task_focus")
        note = encode(card)
        if len(note) > available:
            return
        events = {e["event_id"] for e in item["evidence"] if e.get("event_id")}
        if any(other.get("title") == item["title"] or events.intersection(other.get("source_event_refs", ()))
               or any(e.get("event_id") in events for e in other.get("evidence", ())) for other in visible):
            return
        files = _checked_files(runtime, project, item, manifest, query, request, environment, workspace)
        if not files:
            return
        entry = dedup.prepare("formal", item, card)
        if not entry or dedup.repeated(entry):
            return
    except ContractError:
        raise
    except (sqlite3.Error, OSError, ValueError, TypeError, KeyError):
        return
    runtime.db.execute("SAVEPOINT task_focus_receipt")
    try:
        runtime._record_exposure(project, conversation, None, [item], injected=True, file_observations=files)
    except ContractError:
        raise
    except (sqlite3.Error, OSError, ValueError, TypeError, KeyError):
        runtime.db.execute("ROLLBACK TO task_focus_receipt")
        return
    finally:
        runtime.db.execute("RELEASE task_focus_receipt")
    dedup.record(entry)
    return note
