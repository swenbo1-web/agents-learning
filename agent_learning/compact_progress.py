"""Bounded current-task recovery after repeated context compaction."""
from __future__ import annotations

import json
import math
import re
import sqlite3
import time
from functools import cached_property

from .work_files import checkout_key


_STATUS = re.compile(r"进度|进展|完成度|\b(?:progress|status)\b", re.I)
_AS_OF = re.compile(r"截至|截止到|\bas of\b", re.I)
# A measurement perspective can look like a conditional instruction. Ignore
# only this cue for ranking; directives, limitations and risks still apply.
_MEASURE = re.compile(
    r"如果按(?:照)?(?=(?:覆盖率|完成度|进度|百分比|比例)(?:计算|统计|衡量|估算|来算)?[，, ]?"
    r"(?:完成度|进度|比例)?(?:大?约)?(?:为|是|有|达到)?(?:\d{1,3}[%％]|[一二三四五六七八九十]成)(?:[。！？\n]|$))")


def recovery_stage(goal):
    """A request for a status report can legitimately need older reports."""
    from .automatic_relevance import single_stage
    stage = single_stage(goal)
    return stage[0] if stage and not _STATUS.search(goal) else None


def _progress_stage(body):
    """Date the lead only. A mixed report is not a disposable snapshot."""
    from .automatic_relevance import single_stage
    if (body.get("type") != "public_summary" or body.get("validation_level") != "reported"
            or body.get("completion", "complete") != "complete"):
        return None
    lead = body["summary"][:180]
    anchor = _AS_OF.search(lead)
    if not anchor or not _STATUS.search(lead.partition("\n")[0]):
        return None
    introduction = lead[anchor.end():].strip()
    stage = single_stage(introduction)
    if not stage:
        clause = re.split(r"[，,。；;！？\n]|[.!?](?=\s|$)", introduction, maxsplit=1)[0]
        stage = single_stage(clause)
    return stage[0] if stage else None


def earlier_snapshot(body, current):
    """Only a wholly unambiguous, unprotected report can become a fallback."""
    from .automatic_relevance import reusable_guidance, single_stage
    from .work_handoff import carries_handoff_details
    number = _progress_stage(body)
    if number and number < current - 1:
        text = body["summary"]
        if single_stage(text) and not carries_handoff_details(text) and not reusable_guidance(body["title"], text):
            return number
    return None


def _protected_report(body):
    from .automatic_relevance import reusable_guidance
    from .work_handoff import carries_handoff_details
    text = _MEASURE.sub("", body["summary"])
    return carries_handoff_details(text) or reusable_guidance(body["title"], text)


def _delivery_heading(body):
    """Recognize a qualified report even when it cannot outrank another hit."""
    from .automatic_relevance import _PHASE, _STAGE_RESULT, single_stage
    from .work_handoff import needs_recovery
    heading = body["summary"].strip().partition("\n")[0][:180]
    stage = single_stage(heading)
    if not stage or not _STAGE_RESULT.search(heading):
        return None, None
    if _STATUS.search(heading) or needs_recovery(heading) or not _STAGE_RESULT.match(stage[1]):
        return stage[0], None
    return stage[0], heading[:_PHASE.search(heading).start()].strip("#* _-:：").casefold()


def _same_stage_subject(goal, report, subject, current):
    """A literal shared subject is required in addition to the normal match gates."""
    from .automatic_relevance import _PHASE, _phase_number
    marker = _PHASE.search(goal)
    if not marker or len(subject) < 4:
        return False
    prefix = goal[:marker.start()].rstrip().casefold()
    if (not prefix.endswith(subject) or subject[0].isascii() and len(prefix) > len(subject)
            and re.match(r"[a-z0-9_]", prefix[-len(subject) - 1])):
        return False
    # Never infer that a heading dates a report discussing current work.
    text = report["summary"]
    if any(_phase_number(m) >= current - 1 for m in _PHASE.finditer(text)):
        return False
    # A report can put a module name in the heading and its subject immediately
    # after 'as of'. An arbitrary collection of terms in the body is insufficient.
    lead = text[:_PHASE.search(text).start()].casefold()
    return all((re.search(r"(?<![a-z0-9_])" + re.escape(part) + r"(?![a-z0-9_])", lead)
                if part.isascii() else part in lead) for part in subject.split())


class _Report:
    """Visible projections of one report. Never join different source bindings."""

    def __init__(self, local):
        self.parts = []
        self.local = local
        self.previous = None

    @cached_property
    def primary(self):
        from .work_memory import _body_projection
        row = next((r for r, main in self.parts if main), self.parts[0][0])
        return row, _body_projection(row)

    @cached_property
    def stage(self):
        body = self.primary[1]
        return _progress_stage(body) or _delivery_heading(body)[0]

    @cached_property
    def guarded(self):
        # A segment can outrank its parent. Check every visible sibling for
        # qualifications, but only for reports that can occupy an actual slot.
        from .work_memory import _body_projection
        row, body = self.primary
        return bool(self.stage and (_protected_report(body) or any(
            _protected_report(_body_projection(hit)) for hit, _ in self.parts if hit is not row)))

    def intact_heading(self, query):
        from .work_memory import _body_projection, _same_delivery_preview
        row, body = self.primary
        if row["event_id"] != body.get("public_message_id"):
            return False
        if body.get("coverage", {}).get("full_original_available"):
            return True
        # A matching local opening segment can explain clipping. Missing
        # host text cannot. Neither kind of segment is a task handoff.
        for hit, main in self.parts:
            if not main:
                part = _body_projection(hit)
                coverage = part.get("coverage", {})
                if (coverage.get("segment") == 0 and coverage.get("full_original_available")
                        and _same_delivery_preview(self.primary, (hit, part), query)):
                    return True
        return False

    def alternative(self, body, query, plan, current):
        """Only weak status previews compete with the adjacent delivery."""
        from .work_memory import _work_preview
        if not self.previous or self.guarded or body.get("coverage", {}).get("segment"):
            return None
        row, original = self.primary
        stage = _progress_stage(original)
        prior, subject = self.previous
        if (not stage or stage >= current - 1 or row["created"] >= prior["created"]
                or row["task_id"] == prior["task_id"] or not _same_stage_subject(query, original, subject, current)
                or not self.intact_heading(query)):
            return None
        preview = _work_preview(body["summary"], query, _plan=plan)
        if preview and body["summary"].startswith(preview):
            return prior["event_id"]
        return None


def stage_reports(rows, reader, goal):
    """Index the bounded pool and prioritize corrections to identical leads."""
    from .work_handoff import _CORRECTION
    from .work_memory import _public_boundary
    groups, reports, openings = {}, {}, {}
    latest = latest_at = None
    for i, row in enumerate(rows):
        if row["history_only"] or row["agent"] or not row["event_id"]:
            continue
        body = json.loads(row["body"])
        parent = body.get("public_message_id")
        if (not parent or body.get("assignment_id")
                or body.get("type") not in {"public_summary", "user_correction"}):
            continue
        key = (parent, _public_boundary(row, body), body.get("task_write_version"))
        group = groups.get(key)
        if group is None:
            group = groups[key] = _Report(reader.prior_task(row, body))
        main = parent == row["event_id"]
        group.parts.append((row, main))
        if main and row["conversation"] == reader.binding[0] and row["workspace_key"] == reader.checkout:
            if latest_at is None or row["created"] > latest_at:
                latest, latest_at = group, row["created"]
            elif row["created"] == latest_at and group is not latest:
                latest = None  # No reliable ordering between the two reports.
        if (body.get("type") == "public_summary" and body.get("completion") == "complete"
                and body.get("validation_level") == "reported"):
            reports[row["id"]] = group
            if main and group.local:
                lead = body["summary"][:80]
                if _STATUS.search(lead) and _AS_OF.search(lead):
                    openings.setdefault((body["title"], lead), []).append((i, body))

    # Interchange only the positions occupied by the same dated opening.
    # The normal relevance and source checks still apply to every row.
    for copies in openings.values():
        if len(copies) < 2:
            continue
        first, original = copies[0]
        stage = _progress_stage(original)
        if not stage or stage >= reader.recovery_stage - 1 or reports[rows[first]["id"]].guarded:
            continue
        for index, body in copies:
            if _CORRECTION.search(body["summary"]) and _progress_stage(body) == stage:
                rows[first], rows[index] = rows[index], rows[first]
                break

    if latest:
        row, body = latest.primary
        if row["id"] in reports and latest.local:
            completed, subject = _delivery_heading(body)
            if completed == reader.recovery_stage - 1 and subject and latest.intact_heading(goal):
                for group in groups.values():
                    if group is not latest and group.local:
                        group.previous = (row, subject)
    return reports


def prefer_delivery(rows, delivery):
    """Use the first competing slot, then keep at most one pointer per stage."""
    current, body = delivery
    if body.get("coverage", {}).get("segment"):
        return rows  # A continuation can match by title alone.
    selected, pointers = [], {}
    placed = False
    for row in rows:
        if "replaced_by" in row.keys():
            pointers.setdefault(row["history_stage"], row)
        elif row["id"] != current["id"]:
            selected.append(row)
            continue
        if not placed:
            selected.append(dict(current, stage_delivery=body["public_message_id"]))
            placed = True
    return selected + list(pointers.values())


def prior_references(runtime, project, conversation, task, workspace, previous, environment):
    """Only complete reported facts from the preceding context can anchor a recovery."""
    from .context_dedup import POLICY_VERSION, scope_key
    if not workspace or previous["epoch"] < 1:
        return {}
    scope = scope_key(runtime, conversation, None, workspace, task, previous["epoch"], environment)
    try:
        injected = json.loads(previous["injected"])
        if not isinstance(injected, list) or not 1 <= len(injected) <= 3:
            return {}
        rows = runtime.db.execute(
            "SELECT item_id,revision,source_version,material_key,text_key,created FROM context_delivery_cache "
            "WHERE project=? AND scope=? AND policy=? AND channel='formal' AND conversation=? AND agent='' "
            "LIMIT 4", (project, scope, POLICY_VERSION, conversation)).fetchall()
        # The cache may be trimmed independently. A surviving subset
        # must not make a different selection look like the previous set.
        if len(rows) != len(injected) or {f"{row[0]}@{row[1]}" for row in rows} != set(injected):
            return {}
        # A spare task-focus title is neither a complete fact nor a missing
        # receipt. Exclude only that exact, demonstrably index-only entry,
        # after checking the complete set of cached delivery identities.
        if len(rows) > 1 and any(not row[4] for row in rows):
            refs = json.loads(previous["retrieval_refs"])
            extra = [(ref.get("knowledge_id"), str(ref.get("revision"))) for ref in refs
                     if isinstance(ref, dict) and ref.get("match") == {"task_focus": True}]
            if len(extra) == 1:
                rows = [r for r in rows if not (tuple(r[:2]) == extra[0] and not r[4]
                                               and isinstance(r[3], str) and r[3].endswith(":[]"))]
        now = time.time()
        if any(not row[4] or type(row[5]) not in (int, float) or not 0 < row[5] <= now for row in rows):
            return {}
        return {tuple(row[:5]): row[5] for row in rows}
    except (sqlite3.Error, ValueError, TypeError):
        return {}  # A missing optional cache cannot invalidate ordinary retrieval.


def repeated_reference(previous, entry, card):
    # The formal text key requires complete content, conditions and metadata.
    # Equal IDs alone cannot establish unchanged evidence or displayed text.
    return bool(previous and entry and entry.get("text_key") and not card.get("read_required")
                and not card.get("source_caveat") and not card.get("problem_changed")
                and card.get("source_health") == "valid"
                and tuple(entry[k] for k in ("item_id", "revision", "source_version", "material_key", "text_key"))
                in previous)


def repeated_background(previous, item, body, task, epoch, *, first):
    from .work_handoff import carries_handoff_details
    from .work_memory import _same_exposure_task, _work_file_risk
    # The leading record anchors freshness to the immediately preceding
    # context. An index displaced by a newer edit must keep its *actual*
    # earlier receipt instead of being marked as shown at every compaction.
    seen = previous["context_epoch"]
    if (type(epoch) is not int or epoch <= 1 or type(seen) is not int or not 0 < seen < epoch
            or (first and seen != epoch - 1)):
        return False
    if not first and any(carries_handoff_details(body.get(key, "")) for key in ("title", "summary")):
        return False
    return (not item.get("pending_counterexample_count") and not item.get("_source_risk_kind")
            and previous["method"] == "hook" and previous["delivery"] == "persistent"
            and previous["source_version"] == item["source_version"] and previous["revision"] == item["revision"]
            and _same_exposure_task(previous["task_key"], task) and not _work_file_risk(item))


def _usable(item, owner):
    from .work_memory import _work_file_risk, _work_source_recheck
    files = item.get("files", ())
    return (item.get("type") == "file_change" and item.get("task_binding_known") is True
            and item.get("automatic_eligible", True) and item.get("source_version")
            and item.get("state") == "unknown" and item.get("validation_level") == "tool_observed"
            and item.get("completion") == "complete" and not item.get("file_projection_incomplete")
            and not item.get("file_state_changed") and not item.get("source_changed")
            and not item.get("_source_risk_kind") and not item.get("pending_counterexample_count")
            and not _work_source_recheck(item) and not _work_file_risk(item)
            and item.get("files_count") == len(files) == 1 and files[0].get("checkout_key") == owner
            and files[0].get("relation") == "write_target"
            and files[0].get("current_version", {}).get("status") == "stat_observed"
            and files[0].get("version_changed") is False)


def recent_write(runtime, project, conversation, task, workspace, items, excluded, *, references=None):
    """Bound the read by conversation *before* testing task and file eligibility."""
    from .runtime import digest
    if not workspace or any(i.get("reference_role") == "task_handoff" for i in items):
        return None
    if len(items) >= 2:
        times = [item.get("_previous_background_at") for item in items[:2]]
    elif not items and references:
        times = references.values()
    else:
        return None
    if not all(type(t) in (int, float) and math.isfinite(t) and t > 0 for t in times):
        return None
    owner = checkout_key(workspace)
    rows = runtime.db.execute(
        "SELECT id,event_id,revision,source_hash,created,workspace_key,task_id,task_revision,agent,body "
        "FROM work_memories WHERE project=? AND conversation=? AND created>? AND created<=? "
        "ORDER BY created DESC LIMIT 12", (project, conversation, max(times), time.time()))
    for row in rows:
        if (not row["event_id"] or row["event_id"] == excluded or row["agent"] is not None
                or row["workspace_key"] != owner or row["task_id"] != task["id"]
                or row["task_revision"] != task["revision"]):
            continue
        if not isinstance(row["body"], str):
            return None
        body = json.loads(row["body"])
        if not isinstance(body, dict):
            return None
        if body.get("type") != "file_change" or body.get("assignment_id") is not None:
            continue
        # Never walk back to an older edit when the latest one cannot be verified.
        if (any(i["memory_id"] == row["id"] for i in items)
                or not isinstance(body.get("coverage", {}), dict)
                or body.get("validation_level") != "tool_observed"):
            return None
        # Freeze the captured file identity here. Only the final transaction
        # needs to load the live file, evidence graph and publication state.
        links = runtime.db.execute(
            "SELECT relative_path,version,checkout_key,relation FROM work_file_links "
            "WHERE project=? AND event_id=? LIMIT 2", (project, row["event_id"])).fetchall()
        if len(links) != 1 or links[0]["checkout_key"] != owner or links[0]["relation"] != "write_target":
            return None
        return {"memory_id": row["id"], "revision": row["revision"], "created": row["created"],
                "event_id": row["event_id"], "source_hash": row["source_hash"], "body_hash": digest(row["body"]),
                "path": links[0]["relative_path"], "version": json.loads(links[0]["version"])}
    return None


def recovery_index(runtime, project, conversation, task, proposal, workspace, query, notices):
    """Revalidate at assembly. Never quote tool output or turn a write into a result."""
    from .runtime import ContractError, digest
    owner = checkout_key(workspace)
    try:
        # A source digest alone does not establish who owns the event.
        row = runtime.db.execute(
            "SELECT m.body FROM work_memories m JOIN events e ON e.project=m.project AND e.id=m.event_id "
            "WHERE m.project=? AND m.id=? AND m.conversation=? AND m.workspace_key=? "
            "AND m.task_id=? AND m.task_revision=? AND m.agent IS NULL AND m.created=? "
            "AND m.event_id=? AND m.source_hash=? AND e.capture_digest=m.source_hash "
            "AND e.conversation=m.conversation AND e.task_id=m.task_id AND e.task_revision=m.task_revision "
            "AND e.agent IS NULL AND e.assignment_id IS NULL AND e.type='PostToolUse' AND e.created=m.created",
            (project, proposal["memory_id"], conversation, owner, task["id"], task["revision"],
             proposal["created"], proposal["event_id"], proposal["source_hash"])).fetchone()
        if row is None or digest(row["body"]) != proposal["body_hash"]:
            return None
        checked = runtime.work_validate_items(project, [proposal], workspace=workspace,
                                              applicability_query=query, _notice_gate=notices)
    except ContractError:
        raise
    except (sqlite3.Error, OSError, ValueError, TypeError, KeyError):
        return None  # An optional replacement must not take the original index down with it.
    if not checked or not _usable(checked[0], owner):
        return None
    current = checked[0]
    file = current["files"][0]
    if (current["source_event_refs"] != [proposal["event_id"]] or file["relative_path"] != proposal["path"]
            or file["version"] != proposal["version"]):
        return None
    card = {k: current[k] for k in ("memory_id", "revision", "state", "validation_level")}
    card.update(title="本任务写入目标，结果待核实", read_required=True,
                files=[{"path": file["relative_path"]}])
    coverage = current.get("coverage", {})
    if coverage.get("truncated") or coverage.get("full_original_available") is False:
        card["source_coverage"] = "partial"
    elif coverage.get("full_original_available") is not True:
        card["source_coverage"] = "unknown"
    return current, card
