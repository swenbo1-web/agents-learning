"""Project archive projections for observations explicitly withdrawn from evidence."""
from collections import defaultdict
import json
import re

from .feedback_evidence import feedback_case_memberships, feedback_parent_queries


_EVENT_PARENT = {"PublicMessageSegment": "public_message_id", "Stop": "proven_public_response_event",
                 "PhaseRequestContext": "original_event_id"}
_WORK_SOURCES = ("classification_source_event", "public_message_id", "proven_public_response_event")
_ARCHIVE_EVENT_ID = re.compile(r"(?:[0-9a-f]{64}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\Z")
_ARCHIVE_CANDIDATE_ID = re.compile(r"[0-9a-f]{32}\Z")


def _load(raw):
    try:
        return json.loads(raw)
    except (ValueError, TypeError, RecursionError):
        return None


def _object(raw):
    value = _load(raw)
    return value if isinstance(value, dict) else {}


def _references(value):
    return [ref for ref in value if isinstance(ref, str) and ref] if isinstance(value, list) else []


def _review_candidates(body):
    if body.get("source_invalidated") is True:
        return _references(body.get("candidate_refs"))
    response = body.get("response")
    results = response.get("results") if isinstance(response, dict) else None
    return _references([item.get("candidate_id") for item in results if isinstance(item, dict)]) if isinstance(results, list) else []


def _legacy_feedback(db, project, archive):
    """Index case descendants by scope and capture order, without expanding pairs."""
    descendants = defaultdict(list)
    for identity, sequence, *scope in feedback_case_memberships(db, project, archive=archive, legacy=True):
        descendants[tuple(scope)].append((sequence, identity))
    sources = defaultdict(list)
    if descendants:
        for members in descendants.values():
            members.sort(key=lambda item: item[0])
        for identity, sequence, *scope in feedback_case_memberships(db, project, archive=archive, legacy=False):
            scope = tuple(scope)
            if isinstance(identity, str) and identity and scope in descendants:
                sources[identity].append((scope, sequence))
    return sources, descendants


def affected_archive_rows(db, project, *, archive=False):
    """Follow exact stored dependencies in the source or the detached archive."""
    prefix = "archive_" if archive else ""

    def rows(table, fields, clause=""):
        return db.execute(f"SELECT {fields} FROM {prefix}{table} WHERE project=? {clause}", (project,))

    invalid = {identity for identity, in rows("events", "id", "AND outcome='invalidated'")}
    if not invalid:
        return {}

    edges = defaultdict(set)

    def link(source, identity, target, *key):
        if isinstance(identity, str) and identity:
            edges[(source, identity)].add((target, *key))

    for identity, kind, payload in rows("events", "id,type,payload",
            "AND type IN ('PublicMessageSegment','Stop','PhaseRequestContext','WorkSummaryRequested','CandidateReview')"):
        body = _object(payload)
        if kind in _EVENT_PARENT:
            link("events", body.get(_EVENT_PARENT[kind]), "events", identity)
        elif kind == "WorkSummaryRequested":
            for parent in _references(body.get("source_event_refs")):
                link("events", parent, "events", identity)
        else:
            for candidate in _review_candidates(body):
                link("candidates", candidate, "events", identity)
                link("redirects", candidate, "events", identity)
    feedback = f"(SELECT {'archive_sequence' if archive else 'rowid'},* FROM {prefix}events WHERE project=?) child"
    exact_feedback, _ = feedback_parent_queries(feedback, archive=archive, ordered=True)
    for identity, parent in db.execute(exact_feedback, (project,)):
        link("events", parent, "events", identity)
    legacy_sources, legacy_descendants = _legacy_feedback(db, project, archive)
    for identity, event, raw in rows("work_memories", "id,event_id,body"):
        link("events", event, "work_memories", identity)
        body = _object(raw)
        for key in _WORK_SOURCES:
            link("events", body.get(key), "work_memories", identity)
    for memory, event in rows("work_memory_sources", "memory_id,event_id"):
        link("events", event, "work_memories", memory)
    if archive:
        cases = rows("problem_events", "problem,event", "AND role IS NOT 'history_related'")
    else:
        cases = db.execute("SELECT pe.problem,pe.event FROM problem_events pe JOIN problems p ON p.id=pe.problem "
                           "WHERE p.project=? AND pe.role IS NOT 'history_related'", (project,))
    for problem, event in cases:
        link("events", event, "problems", problem)
    published = set()
    for identity, problem, status, raw in rows("candidates", "id,problem,status,body"):
        refs = _references(_object(raw).get("evidence_refs"))
        for event in refs:
            link("events", event, "candidates", identity)
        if not refs:
            link("problems", problem, "candidates", identity)
        if status == "published":
            published.add(identity)
    for event, candidate in rows("candidate_reference_lineage", "event_id,candidate_id"):
        link("candidates", candidate, "events", event)
        if candidate in published:
            link("redirects", candidate, "events", event)
    for identity, revision, candidate, raw in rows("knowledge_sources", "knowledge_id,revision,candidate_id,evidence_refs"):
        link("candidates", candidate, "knowledge", identity, revision)
        # A published candidate can lead a consumer to the formal claim. Keep
        # its own independent body if only the redirect is compromised.
        if candidate in published:
            edges[("knowledge", identity, revision)].add(("redirects", candidate))
        for event in _references(_load(raw)):
            link("events", event, "knowledge", identity, revision)
    for identity, revision, raw in rows("knowledge", "id,revision,body"):
        body = _object(raw)
        refs = _references(body.get("evidence_refs"))
        for event in refs:
            link("events", event, "knowledge", identity, revision)
        if not refs:
            link("problems", body.get("problem_id"), "knowledge", identity, revision)
    for identity, material, problem in rows("history_units", "id,material_id,problem_id"):
        link("problems", problem, "history_units", identity)
        link("history_units", identity, "history_materials", material)

    affected = defaultdict(set)
    pending = [("events", identity) for identity in invalid]
    while pending:
        table, *identity = pending.pop()
        key = tuple(identity) if table == "knowledge" else identity[0]
        if key in affected[table]:
            continue
        affected[table].add(key)
        pending.extend(edges.pop((table, *identity), ()))
        if table == "events":
            for scope, sequence in legacy_sources.pop(key, ()):
                descendants = legacy_descendants[scope]
                # Once reached, a descendant can be removed from this case's
                # range. A newly reached earlier source can still add more.
                while descendants and descendants[-1][0] > sequence:
                    pending.append(("events", descendants.pop()[1]))
    return affected


def correction_projection(table, row, affected):
    """Return only fields whose export needs a correction tombstone."""
    def hit(name, key):
        return key in affected.get(name, ())

    identity = row.get("id")
    if table == "events" and row["outcome"] == "invalidated":
        return {"payload": "{}"}
    if table == "events" and hit(table, identity):
        field = _EVENT_PARENT.get(row["type"])
        return {"payload": _marker(row["payload"], (field,) if field else (), kind=row["type"])}
    if table == "work_memories" and hit(table, identity):
        return {"body": _marker(row["body"], _WORK_SOURCES)}
    if table == "problems" and hit(table, identity):
        return {"summary": ""}
    if (table == "candidates" and hit(table, identity) or
            table == "knowledge" and hit(table, (identity, row["revision"]))):
        return {"body": _marker(row["body"], ("problem_id",), evidence=True)}
    if table in {"history_units", "history_materials"} and hit(table, identity):
        return {"body": '{"source_invalidated":true}'}
    if table == "work_file_links" and hit("events", row["event_id"]):
        return {"relative_path": "", "path_key": ""}
    if table == "candidate_reference_feedback" and (hit("problems", row["problem_id"]) or
                                                     hit("candidates", row["candidate_id"])):
        return {"summary": ""}
    if table == "knowledge_actions" and (hit("knowledge", (row["knowledge_id"], row["revision"])) or
            any(hit("events", ref) for ref in _references(_load(row["evidence_refs"])))):
        return {**dict.fromkeys(("input", "before_state", "after_state", "response"), "{}"), "reason": ""}
    if table == "knowledge_feedback" and (hit("knowledge", (row["knowledge_id"], row["revision"])) or
                                           hit("problems", row["problem_id"])):
        return {"disposition_receipt": "{}", "disposition_reason": ""}
    return {}


def _marker(raw, fields=(), *, evidence=False, kind=None):
    body = _object(raw)
    marker = {"source_invalidated": True}
    for field in fields:
        reference = body.get(field)
        pattern = _ARCHIVE_CANDIDATE_ID if field == "problem_id" else _ARCHIVE_EVENT_ID
        if isinstance(reference, str) and pattern.fullmatch(reference):
            marker[field] = reference
    if evidence:
        marker["evidence_refs"] = [ref for ref in _references(body.get("evidence_refs"))
                                   if _ARCHIVE_EVENT_ID.fullmatch(ref)]
    if kind == "WorkSummaryRequested":
        marker["source_event_refs"] = [ref for ref in _references(body.get("source_event_refs"))
                                       if _ARCHIVE_EVENT_ID.fullmatch(ref)]
    if kind == "Feedback" and isinstance(body.get("source_event_refs"), list):
        marker["source_event_refs"] = [ref for ref in _references(body["source_event_refs"])
                                       if _ARCHIVE_EVENT_ID.fullmatch(ref)]
    if kind == "CandidateReview":
        marker["candidate_refs"] = [ref for ref in _review_candidates(body) if _ARCHIVE_CANDIDATE_ID.fullmatch(ref)]
    return json.dumps(marker, separators=(",", ":"), sort_keys=True)
