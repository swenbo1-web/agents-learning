"""Offline project diagnostics. No Runtime, model, source text or cleanup actions."""
from __future__ import annotations

from collections import Counter, defaultdict
import json
import math
import re
import sqlite3
import time

from . import knowledge_health
from .knowledge_output import reference_status
from .quality_priority import review_priority
from .review_evidence import available_event_sql
from .tool_receipts import RECEIPT_COLUMNS, RECEIPT_JOIN, interval_seconds, receipt_status


WINDOW_DAYS = 30
FORMAL_LIMIT = 512
CANDIDATE_LIMIT = 512
WORK_LIMIT = 256
DEEP_WORK_LIMIT = 20_000
_WORK_BATCH = 64
OUTPUT_LIMIT = 512
TOOL_RECEIPT_LIMIT = 512
TASK_SAMPLE_LIMIT = 128
QUIET_SECONDS = 900


def _formal(db, project, examples, since, until):
    from .runtime import digest, knowledge_fingerprint

    total, revisions, revoked = db.execute(
        "SELECT count(*),coalesce(sum(n),0),count(*) FILTER(WHERE a.id IS NULL) "
        "FROM (SELECT id,count(*) n FROM knowledge WHERE project=? GROUP BY id) k "
        "LEFT JOIN active a ON a.project=? AND a.id=k.id", (project, project)).fetchone()
    active = db.execute("SELECT count(*) FROM active WHERE project=?", (project,)).fetchone()[0]
    snapshot = knowledge_health.report(db, project, limit=0)
    levels, historical = Counter(), []
    fingerprints, texts, findings_by_id = defaultdict(list), defaultdict(dict), {}
    rows = db.execute(
        "SELECT a.id,a.revision,substr(k.body,1,?) AS body FROM active a LEFT JOIN knowledge k "
        "ON k.project=a.project AND k.id=a.id AND k.revision=a.revision "
        "WHERE a.project=? ORDER BY a.id LIMIT ?", (knowledge_health.MAX_BODY + 1, project, FORMAL_LIMIT))
    for row in rows:
        body, findings = knowledge_health.inspect_active(db, project, row, offline=True)
        level = body.get("validation_level")
        level = level if level in ("reported", "tool_success") else "unknown"
        levels[level] += 1
        identity = {"knowledge_id": row["id"], "revision": row["revision"]}
        status = reference_status(body)
        scoped = status == "historical_scope"
        if status == "pending_decision":
            findings.append(status)
        findings_by_id[row["id"]] = {**identity, "issues": findings, "validation_level": level,
                                     "historical_scope": scoped}
        if scoped:
            historical.append(identity)
        # Stored fingerprints are a projection. Confirm equality from current bodies
        # including applicability, limitations, evidence grade and metadata.
        if not body:
            continue
        if not all(isinstance(body.get(k), str) and body[k].strip() for k in ("content", "title")):
            findings.append("title_or_content_missing")
            continue
        try:
            fingerprints[knowledge_fingerprint(body)].append(identity)
            # A shared passage under different titles is a lead only. Preserve
            # punctuation, case and all non-whitespace characters.
            content = " ".join(body["content"].split())
            if len(content) >= 32:
                title = " ".join(body["title"].split())
                texts[digest(content)].setdefault(title, identity)
        except (KeyError, TypeError, ValueError, RecursionError):
            findings.append("fingerprint_unavailable")
    groups = [items for items in fingerprints.values() if len(items) > 1]
    for items in groups:
        for item in items:
            findings_by_id[item["knowledge_id"]]["issues"].append("exact_duplicate")
    similar = [list(titles.values()) for titles in texts.values() if len(titles) > 1]
    affected = [{key: item[key] for key in ("knowledge_id", "revision", "issues")}
                for item in findings_by_id.values() if item["issues"]]
    issues = Counter(code for item in affected for code in item["issues"])
    priority = review_priority(db, project, since, until, findings_by_id,
                               truncated=active > FORMAL_LIMIT, examples=examples)
    return {"total_ids": total, "revisions": revisions, "active": active, "revoked": revoked,
            "cached_health": {key: snapshot[key] for key in ("state", "snapshot_current", "scanned", "affected")},
            "sample": "active_by_id", "checked": sum(levels.values()), "truncated": active > FORMAL_LIMIT,
            "validation_levels": dict(levels), "historical_scope": len(historical),
            "historical_examples": historical[:examples],
            "with_findings": len(affected), "issue_counts": dict(issues), "examples": affected[:examples],
            "same_content_groups": len(similar),
            "same_content_examples": [items[:examples] for items in similar[:examples]],
            "exact_groups": len(groups), "exact_extra_items": sum(len(items) - 1 for items in groups),
            "duplicate_examples": [items[:examples] for items in groups[:examples]]}, priority


def _pending_evidence(db, project, row):
    """Check only the cited facts, independent of policy and candidate visibility."""
    from .candidate_references import MAX_EVIDENCE
    from .source_evidence import hard_source_issue, tool_success, unresolved_failure
    try:
        body = json.loads(row["body"]) if len(row["body"]) <= knowledge_health.MAX_BODY else None
    except (TypeError, ValueError, RecursionError):
        body = None
    if not isinstance(body, dict):
        return {"candidate_body_invalid"}
    issues = set()
    if (body.get("problem_id"), body.get("problem_revision")) != (row["problem"], row["problem_revision"]):
        issues.add("source_case_mismatch")
    refs = body.get("evidence_refs")
    if (not isinstance(refs, list) or not refs or len(refs) > MAX_EVIDENCE
            or any(not isinstance(ref, str) or not ref or len(ref) > 200 for ref in refs)):
        return issues | {"source_reference_invalid"}
    failed = succeeded = 0
    identity = ("conversation", "task_id", "task_revision")
    query = ("SELECT e.type,e.outcome,e.conversation,e.task_id,e.task_revision,e.rowid AS sequence,pe.role,"
             f"o.conflict AS operation_conflict,o.decision AS operation_decision,{available_event_sql('e')} AS source_available "
             "FROM problem_events pe JOIN events e ON e.id=pe.event "
             "LEFT JOIN operations o ON o.project=e.project AND o.id=e.operation "
             "WHERE pe.problem=? AND e.project=? AND e.id=?")
    for ref in dict.fromkeys(refs):
        evidence = db.execute(query, (row["problem"], project, ref)).fetchone()
        if not evidence:
            issues.add("source_missing")
            continue
        event = dict(evidence)
        if any(event[key] != row[key] for key in identity):
            issues.add("source_identity_mismatch")
        issue = hard_source_issue(event)
        if issue == "source_unresolved_failure" and event["role"] in ("feedback", "conflict"):
            # A feedback role can block automatic use without being a failed tool.
            issues.add("source_" + event["role"] + "_requires_review")
        elif issue:
            issues.add(issue)
        if event["outcome"] == "failed":
            failed = max(failed, event["sequence"])
        if tool_success(event) and not issue:
            succeeded = max(succeeded, event["sequence"])
    if unresolved_failure(failed, succeeded):
        issues.add("source_unresolved_failure")
    if body.get("validation_level") == "tool_success" and not succeeded:
        issues.add("source_tool_success_missing")
    elif body.get("validation_level") not in ("reported", "tool_success"):
        issues.add("candidate_validation_invalid")
    return issues


def _candidates(db, project, examples):
    rows = db.execute(
        "SELECT status,count(*) FROM candidates WHERE project=? GROUP BY status", (project,))
    counts = {status: n for status, n in rows}
    # A pending item may still be relevant, even when its source needs a new review.
    source = ("FROM candidates c LEFT JOIN problems p ON p.project=c.project AND p.id=c.problem "
              "WHERE c.project=? AND c.status IN ('candidate','deferred')")
    pending, missing, changed = db.execute(
        "SELECT count(*),count(*) FILTER(WHERE p.id IS NULL),count(*) FILTER(WHERE p.revision!=c.problem_revision) "
        + source, (project,)).fetchone()
    changes = db.execute("SELECT c.id,c.problem_revision,p.revision " + source
                          + " AND (p.id IS NULL OR p.revision!=c.problem_revision) "
                          "ORDER BY c.created DESC,c.id LIMIT ?", (project, examples))
    checked, affected, overlap, reasons, sample = 0, 0, 0, Counter(), []
    rows = db.execute("SELECT c.id,c.problem,c.problem_revision,substr(c.body,1,?) AS body,"
                      "p.conversation,p.task_id,p.task_revision,p.revision AS current_revision " + source +
                      " ORDER BY c.created DESC,c.id LIMIT ?", (knowledge_health.MAX_BODY + 1, project, CANDIDATE_LIMIT))
    for row in rows:
        checked += 1
        issues = _pending_evidence(db, project, row)
        if issues:
            affected += 1
            overlap += row["current_revision"] != row["problem_revision"]
            reasons.update(issues)
            if len(sample) < examples:
                sample.append({"candidate_id": row["id"], "issues": sorted(issues)})
    return {"by_status": counts, "pending": pending, "pending_problem_missing": missing,
            "with_findings": missing + changed + affected - overlap,
            "evidence_checked": checked, "evidence_with_findings": affected, "truncated": checked < pending,
            "evidence_issues": dict(reasons), "evidence_examples": sample,
            "pending_problem_changed": changed, "problem_examples": [
                {"candidate_id": key, "expected_revision": original, "current_revision": current}
                for key, original, current in changes]}


def _work_findings(db, project, limit):
    # Limit each memory's own references, then look up a small page of unique
    # events. A large summary must not starve its neighbours or expand the page.
    memories = db.execute("""
        SELECT m.id,m.event_id,CASE WHEN json_valid(m.body) THEN json_type(m.body)='object' END,
               json_extract(CASE WHEN json_valid(m.body) THEN m.body END,'$.classification_source_event'),
               (SELECT json_group_array(json_array(event_id,source_hash)) FROM (
                  SELECT s.event_id,s.source_hash FROM work_memory_sources s
                   WHERE s.project=m.project AND s.memory_id=m.id ORDER BY s.event_id LIMIT ?))
          FROM work_memories m WHERE m.project=? ORDER BY m.id LIMIT ?
        """, (knowledge_health.MAX_REFS + 1, project, limit))
    event_sql = (f"SELECT e.id,e.capture_digest,e.outcome,{available_event_sql('e')} AS available,o.conflict,o.decision "
                 "FROM json_each(?) ref CROSS JOIN events e ON e.id=ref.value AND e.project=? "
                 "LEFT JOIN operations o ON o.project=e.project AND o.id=e.operation")
    while batch := memories.fetchmany(_WORK_BATCH):
        keys, plans = set(), []
        for mid, primary, valid, classified, raw in batch:
            refs = json.loads(raw)
            findings = set()
            if not valid:
                findings.add("body_invalid")
            if len(refs) > knowledge_health.MAX_REFS:
                findings.add("source_check_partial")
            if not refs:
                findings.add("source_links_missing")
            sources = dict(refs[:knowledge_health.MAX_REFS])
            for ref in (primary, classified):
                if isinstance(ref, str):
                    sources.setdefault(ref, None)
            keys.update(sources)
            plans.append((mid, primary is None, findings, sources))
        events = {r["id"]: r for r in db.execute(event_sql, (json.dumps(sorted(keys)), project))}
        for mid, summary, findings, sources in plans:
            for ref, expected in sources.items():
                row = events.get(ref)
                if not row:
                    findings.add("source_missing")
                elif not row["available"]:
                    findings.add("source_unavailable")
                elif row["conflict"] or row["outcome"] == "conflict":
                    findings.add("source_conflicted")
                elif row["decision"] == "denied" or row["outcome"] == "denied":
                    findings.add("source_denied")
                elif expected and row["capture_digest"] and expected != row["capture_digest"]:
                    findings.add("source_changed")
            yield mid, summary, findings


def _work(db, project, limit, deadline, example_limit):
    # Yield only after all sources for a memory have been examined. A cold
    # database can interrupt a lookup in the middle of a single memory.
    total = None
    issues, examples = Counter(), []
    checked = affected = summaries = 0
    expired = False
    try:
        total = db.execute("SELECT count(*) FROM work_memories WHERE project=?", (project,)).fetchone()[0]
        rows = _work_findings(db, project, limit)
        while checked < min(total, limit):
            if deadline is not None and time.monotonic() >= deadline:
                expired = True
                break
            mid, summary, findings = next(rows)
            checked += 1
            summaries += summary
            if findings:
                affected += 1
                issues.update(findings)
                if len(examples) < example_limit:
                    examples.append({"memory_id": mid, "issues": sorted(findings)})
    except sqlite3.OperationalError as exc:
        if "interrupted" not in str(exc).lower() or deadline is None or time.monotonic() < deadline:
            raise
        expired = True
    return {"total": total, "sample": "by_id", "checked": checked, "limit": limit,
            "truncated": total is None or total > checked, "deadline_reached": expired,
            "summaries_checked": summaries, "with_findings": affected, "issue_counts": dict(issues),
            "examples": examples}


def _file_repeat_state(first, second):
    # Legacy, pathless and unverifiable cards have no comparable metadata.
    if not all(isinstance(key, str) and re.fullmatch(r"[0-9a-f]{64}", key) for key in (first, second)):
        return "unknown"
    return "same" if first == second else "changed"


def _context(db, project, since, until, examples):
    # Select rowids from the covering owner index before fetching any card arrays.
    rows = db.execute(
        "SELECT scope,delivery,output_chars,substr(cards,1,?) FROM context_output_observations WHERE rowid IN ("
        "SELECT rowid FROM context_output_observations WHERE project=? AND created BETWEEN ? AND ? "
        "ORDER BY created DESC,rowid DESC LIMIT ?) ORDER BY created DESC,rowid DESC",
        (knowledge_health.MAX_BODY + 1, project, since, until, OUTPUT_LIMIT + 1))
    kinds, repeated, previous = Counter(), Counter(), {}
    repeats_by_kind, repeat_chars_by_kind = Counter(), Counter()
    file_repeats, file_chars, file_examples = Counter(), Counter(), defaultdict(Counter)
    file_evidence = Counter()
    outputs = output_chars = metadata_only = malformed = 0
    truncated = False
    for scope, delivery, chars, raw in rows:
        if outputs == OUTPUT_LIMIT:
            truncated = True
            break
        outputs += 1
        output_chars += chars
        try:
            cards = json.loads(raw) if len(raw) <= knowledge_health.MAX_BODY else None
        except (TypeError, ValueError, RecursionError):
            cards = None
        if not isinstance(cards, list):
            malformed += 1
            continue
        metadata_only += not cards
        for card in cards:
            if (not isinstance(card, dict) or type(card.get("chars")) is not int or card["chars"] < 0
                    or not all(isinstance(card.get(k), str) and card[k] for k in ("kind", "digest", "item_id"))):
                malformed += 1
                continue
            kind = card["kind"]
            kinds[kind] += 1
            if kind == "file_update":
                warning = card.get("file_warning")
                state = card.get("file_state_digest")
                verified = isinstance(state, str) and re.fullmatch(r"[0-9a-f]{64}", state)
                if warning == "identity_missing" and verified:
                    file_evidence["identity_missing_with_metadata"] += 1
                elif warning in ("identity_missing", "outside_workspace", "unverified"):
                    file_evidence[warning] += 1
                elif warning is None and verified:
                    file_evidence["verified_metadata"] += 1
                else:
                    file_evidence["unknown"] += 1
            # Scope includes conversation, agent, assignment, checkout, task
            # revision, context epoch and host. Ephemeral calls need fresh delivery.
            if delivery == "persistent" and scope:
                key = scope, kind, card["item_id"]
                version = card.get("revision"), card["digest"]
                prior, prior_state = previous.get(key, (None, None))
                state = card.get("file_state_digest") if kind == "file_update" else None
                if prior == version:
                    repeated[(kind, card["item_id"])] += 1
                    repeats_by_kind[kind] += 1
                    repeat_chars_by_kind[kind] += card["chars"]
                    if kind == "file_update":
                        comparison = _file_repeat_state(prior_state, state)
                        file_repeats[comparison] += 1
                        file_chars[comparison] += card["chars"]
                        file_examples[card["item_id"]][comparison] += 1
                previous[key] = version, state
    return {"sample": "latest_retained", "outputs": outputs, "truncated": truncated,
            "output_chars": output_chars, "metadata_only": metadata_only, "malformed": malformed,
            "cards_by_kind": dict(kinds), "persistent_exact_repeats": sum(repeated.values()),
            "repeats_by_kind": dict(repeats_by_kind), "repeat_chars_by_kind": dict(repeat_chars_by_kind),
            "file_updates_by_evidence": dict(file_evidence),
            "file_update_repeats_by_state": dict(file_repeats),
            "file_update_repeat_chars_by_state": dict(file_chars),
            "repeat_chars": sum(repeat_chars_by_kind.values()), "repeat_examples": [
                {"kind": kind, "item_id": identity, "repeats": n,
                 **({"file_state_counts": dict(file_examples[identity])} if kind == "file_update" else {})}
                for (kind, identity), n in repeated.most_common(examples)]}


def _tool_receipts(db, project, since, until):
    """Sample recent Pre callbacks and classify their current, bound operation.

    An operation can get a late Post after a Stop. Do not infer success,
    failure or a missing callback from the outcome column alone.
    """
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND tbl_name='events' "
                      "AND name='events_project_type'").fetchone():
        return {"available": False, "checked": None, "by_status": {}, "post_unknown_by_tool": {},
                "intervals": None, "truncated": True}
    rows = db.execute(f"""
        WITH recent AS (
            SELECT rowid AS seq,id,project,conversation,operation,agent,assignment_id,task_id,
                   task_revision,task_write_version,execution_epoch,outcome,created
            FROM events INDEXED BY events_project_type
            WHERE project=? AND type='PreToolUse' ORDER BY rowid DESC LIMIT ?
        )
        SELECT e.operation,e.created,last.created,o.tool_name,{RECEIPT_COLUMNS}
        FROM recent e {RECEIPT_JOIN}
        ORDER BY e.seq DESC""", (project, TOOL_RECEIPT_LIMIT + 1))
    seen, counts, unknown_tools = set(), Counter(), Counter()
    intervals = {"paired_ge_60s": 0, "awaiting_ge_60s": 0, "invalid_clock": 0,
                 "max_pre_to_post_s": None, "max_awaiting_s": None}
    truncated = False
    for i, row in enumerate(rows):
        if i == TOOL_RECEIPT_LIMIT:
            truncated = True
            break
        operation, created, last_time, tool, *binding = row
        if type(created) not in (int, float) or not math.isfinite(created):
            truncated = True
            continue
        if not since <= created <= until or (operation and operation in seen):
            continue
        seen.add(operation)
        status = receipt_status(*binding)
        counts[status] += 1
        if status == "post_unknown":
            # Custom tool names can contain project or account identifiers.
            unknown_tools[tool if tool in ("Bash", "apply_patch", "view_image") else "other"] += 1
        # A callback interval includes scheduling and host delivery. It cannot
        # tell us how long the command ran, or whether a pending call failed.
        waiting = status == "awaiting_post"
        if waiting or status in ("succeeded", "failed", "running", "call_completed", "post_unknown"):
            seconds = interval_seconds(created, until if waiting else last_time, until)
            if seconds is None:
                intervals["invalid_clock"] += 1
                continue
            key = "max_awaiting_s" if waiting else "max_pre_to_post_s"
            intervals[key] = max(intervals[key] or 0, round(seconds, 3))
            if seconds >= 60:
                intervals["awaiting_ge_60s" if waiting else "paired_ge_60s"] += 1
    return {"available": True, "sample": "latest_retained_pre", "limit": TOOL_RECEIPT_LIMIT,
            "checked": sum(counts.values()), "by_status": dict(counts), "truncated": truncated,
            "post_unknown_by_tool": dict(unknown_tools), "intervals": intervals}


def _task_continuity(db, project, since, until, examples):
    """Find recent active tasks worth checking with the host. Silence is not a failure."""
    rows = db.execute("SELECT id,conversation,revision,write_version,status,updated FROM tasks "
                      "WHERE project=? ORDER BY conversation LIMIT ?", (project, TASK_SAMPLE_LIMIT + 1)).fetchall()
    quiet, sample = 0, []
    for task, conversation, revision, version, status, updated in rows[:TASK_SAMPLE_LIMIT]:
        if status != "active" or updated > until - QUIET_SECONDS:
            continue
        recent = db.execute("SELECT task_id,type,created,task_revision,agent FROM events INDEXED BY events_scope "
                            "WHERE project=? AND conversation=? ORDER BY created DESC,rowid DESC LIMIT 32",
                            (project, conversation)).fetchall()
        if not recent or not since <= recent[0][2] <= until - QUIET_SECONDS:
            continue
        # A summary, a child's event or a delayed Post can follow a normal Stop.
        # Only new work on the same root task can reopen the inspection hint.
        last = next((e for e in recent if not e[4] and e[1] in {
            "SessionStart", "UserPromptSubmit", "TaskUpdate", "PreToolUse", "Stop", "Interrupt"}), None)
        if (not last or last[1] in {"Stop", "Interrupt"} or last[0] != task
                or last[3] != revision or last[2] < since):
            continue
        quiet += 1
        if len(sample) < examples:
            running = db.execute("SELECT 1 FROM operations INDEXED BY operations_task "
                                 "WHERE project=? AND conversation=? AND task_id=? AND task_revision=? "
                                 "AND state='running' LIMIT 1", (project, conversation, task, revision)).fetchone()
            sample.append({"task_id": task, "revision": revision, "write_version": version,
                           "last_event_type": recent[0][1], "idle_seconds": int(until - recent[0][2]),
                           "next_action": "check_background_tool" if running else "check_host_and_session_context"})
    return {"sample_limit": TASK_SAMPLE_LIMIT, "truncated": len(rows) > TASK_SAMPLE_LIMIT,
            "quiet_seconds": QUIET_SECONDS, "quiet_active": quiet, "examples": sample,
            "interruption_confirmed": False}


def _codex_writer(db, project):
    """Only slow admissions/transactions are counted. These are cumulative, not 30-day totals."""
    from .codex_receipts import SLOW_MS, WRITER_METRICS
    from .event_capture import HOOK_KINDS
    names = (*WRITER_METRICS, "receipt_recovered", "receipt_discarded", "interrupt_recovered")
    keys = ["codex_" + name for name in names]
    keys.extend(f"codex_{name}_{kind}" for kind in HOOK_KINDS for name in WRITER_METRICS)
    marks = ",".join("?" for _ in keys)
    totals = dict(db.execute(f"SELECT name,value FROM metrics WHERE project=? AND name IN ({marks})",
                             (project, *keys)))
    by_hook = {}
    for kind in sorted(HOOK_KINDS):
        sample = {name: totals.get(f"codex_{name}_{kind}", 0) for name in WRITER_METRICS}
        if any(sample.values()):
            by_hook[kind] = sample
    return {"threshold_ms": SLOW_MS, "lifetime": {name: totals.get("codex_" + name, 0) for name in names},
            "by_hook": by_hook}


def _usage(db, project, since, until):
    args = project, since, until
    exposures = dict(db.execute(
        "SELECT method,count(*) FROM learning_exposures WHERE project=? AND created BETWEEN ? AND ? GROUP BY method",
        args))
    adoptions = db.execute(
        "SELECT count(*) FROM knowledge_adoptions WHERE project=? AND created BETWEEN ? AND ?", args).fetchone()[0]
    return {"task_exposures": exposures, "reported_adoptions": adoptions}


def project_quality(db, project, *, now=None, deep_work=False, deadline=None, examples=5):
    """Audit a query-only connection with the caller's SQLite progress deadline.

    Counts describe retained data. Findings are review hints, not evidence of
    semantic error. Different issues can affect the same item.
    """
    if not db.execute("PRAGMA query_only").fetchone()[0]:
        raise ValueError("quality report requires a query-only connection")
    if type(examples) is not int or not 0 <= examples <= 100:
        raise ValueError("examples must be between 0 and 100")
    until = time.time() if now is None else now
    since = until - WINDOW_DAYS * 86400
    owned = not db.in_transaction
    factory = db.row_factory
    try:
        db.row_factory = sqlite3.Row
        if owned:
            db.execute("BEGIN")
        if not db.execute("SELECT 1 FROM projects WHERE id=?", (project,)).fetchone():
            raise ValueError("unknown project")
        formal, priority = _formal(db, project, examples, since, until)
        return {"project_id": project, "read_only": True, "as_of": until, "window_days": WINDOW_DAYS,
                "semantic_verification": False, "formal": formal, "review_priority": priority,
                "candidates": _candidates(db, project, examples),
                "tool_receipts": _tool_receipts(db, project, since, until),
                "task_continuity": _task_continuity(db, project, since, until, examples),
                "codex_writer": _codex_writer(db, project),
                "context": _context(db, project, since, until, examples), "usage": _usage(db, project, since, until),
                "work": _work(db, project, DEEP_WORK_LIMIT if deep_work else WORK_LIMIT, deadline, examples)}
    finally:
        db.row_factory = factory
        if owned and db.in_transaction:
            db.rollback()
