"""Feedback provenance survives presentation clipping and legacy case storage."""
from __future__ import annotations

import json


def prepare_feedback(payload, refs, budget):
    from .event_capture import prepare_event
    from .runtime import clean, digest, encode

    metadata = {"source_event_refs": refs}
    reserve = len(encode(metadata)) - 1
    if budget - reserve < len(encode({"truncated": True})):
        # The exact case membership remains authoritative for a compact record.
        # Null records that relationship without pretending to keep a subset.
        metadata = {"source_event_refs": None}
        reserve = len(encode(metadata)) - 1
    text, _ = prepare_event(payload, budget - reserve)
    return encode({**json.loads(text), **metadata}), digest(clean({**payload, "source_event_refs": refs}))


_FEEDBACK_PAYLOAD = "CASE WHEN json_valid(child.payload) THEN child.payload ELSE '{}' END"
_EXACT_SOURCES = f"json_type({_FEEDBACK_PAYLOAD},'$.source_event_refs') IS 'array'"
_SAME_SCOPE = ("parent.project=child.project AND parent.conversation=child.conversation "
               "AND parent.task_id IS child.task_id AND parent.task_revision IS child.task_revision")


def feedback_parent_queries(children, *, archive=False, include_child=True, ordered=False):
    """Return two edge queries over a caller-selected `child` event relation."""
    prefix = "archive_" if archive else ""
    sequence = "archive_sequence" if archive else "rowid"
    identity = "child.id," if include_child else ""
    join = "CROSS JOIN" if ordered else "JOIN"
    same_scope = f"{_SAME_SCOPE} AND parent.{sequence}<child.{sequence}"
    exact = (f"SELECT {identity}ref.value FROM {children} {join} json_each({_FEEDBACK_PAYLOAD},'$.source_event_refs') ref "
             f"{join} {prefix}events parent ON parent.id=ref.value AND {same_scope} "
             f"WHERE child.type='Feedback' AND {_EXACT_SOURCES} AND ref.type='text'")
    # Older storage contains the case relationship only. A related history
    # link or an observation added after capture cannot establish ancestry.
    legacy = (f"SELECT {identity}parent.id FROM {children} "
              f"{join} {prefix}problem_events owner ON owner.event=child.id AND owner.role='feedback' "
              f"{join} {prefix}problem_events source ON source.problem=owner.problem "
              "AND source.role NOT IN ('feedback','history_related') "
              f"{join} {prefix}events parent ON parent.id=source.event AND {same_scope} "
              f"WHERE child.type='Feedback' AND NOT ({_EXACT_SOURCES})")
    if archive:
        legacy += " AND owner.project=child.project AND source.project=child.project"
    return exact, legacy


def legacy_feedback_descendants():
    """Expand a correction's affected event IDs through indexed case membership."""
    return ("SELECT child.id FROM affected "
            "CROSS JOIN events parent ON parent.id=affected.id "
            "CROSS JOIN problem_events source ON source.event=affected.id "
            "AND source.role NOT IN ('feedback','history_related') "
            "CROSS JOIN problem_events owner ON owner.problem=source.problem AND owner.role='feedback' "
            f"CROSS JOIN events child ON child.id=owner.event AND {_SAME_SCOPE} AND parent.rowid<child.rowid "
            f"WHERE child.type='Feedback' AND NOT ({_EXACT_SOURCES})")


def feedback_case_memberships(db, project, *, archive, legacy):
    """Read the members of one side of the legacy provenance relationship."""
    prefix = "archive_" if archive else ""
    sequence = "archive_sequence" if archive else "rowid"
    same_project = " AND pe.project=child.project" if archive else ""
    condition = (f"pe.role='feedback' AND child.type='Feedback' AND NOT ({_EXACT_SOURCES})"
                 if legacy else "pe.role NOT IN ('feedback','history_related')")
    return db.execute(
        f"SELECT child.id,child.{sequence},pe.problem,child.conversation,child.task_id,child.task_revision "
        f"FROM {prefix}problem_events pe JOIN {prefix}events child ON child.id=pe.event{same_project} "
        f"WHERE child.project=? AND pe.problem IS NOT NULL AND child.conversation IS NOT NULL AND {condition}",
        (project,))


def feedback_available_sql(event, base_event_available):
    """Recheck old feedback from before withdrawal propagated to descendants."""
    children = ("feedback_ancestors CROSS JOIN events child ON child.id=feedback_ancestors.id "
                f"AND child.project={event}.project")
    # A recursive UNION of IDs deduplicates shared ancestry. Exceeding the
    # evidence budget means the feedback cannot serve as current evidence.
    # Keep the recursive frontier first. The default SQLite planner can instead
    # start from every event in the project before checking each ancestor ID.
    ancestry = " UNION ".join(feedback_parent_queries(children, include_child=False, ordered=True))
    return (f"(WITH RECURSIVE feedback_ancestors(id) AS (SELECT {event}.id UNION {ancestry} LIMIT 257) "
            "SELECT COUNT(*)<257 AND COALESCE(MAX(NOT " + base_event_available("ancestor") + "),0)=0 "
            f"FROM feedback_ancestors JOIN events ancestor ON ancestor.id=feedback_ancestors.id "
            f"AND ancestor.project={event}.project)")
