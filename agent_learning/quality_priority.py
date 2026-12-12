"""Read-only review ordering for active revisions already checked by quality-report."""
from __future__ import annotations

from collections import Counter, defaultdict


RECEIPT_LIMIT = 4096
_RISKS = frozenset({
    "unresolved_counterexample", "unresolved_source_failure", "source_unavailable",
    "source_conflicted", "source_denied", "source_missing", "sources_missing",
    "source_tool_success_missing", "knowledge_record_missing", "body_invalid",
})
_ORDER = ("source_risk", "source_changed", "incomplete_check", "reference_in_use",
          "historical_scope", "repeated_tool_success", "definition_check")


def _receipts(db, project, since, until, current, *, adoptions):
    # The window indexes cover project, created, rowid. Limit the raw receipts
    # before deduplication so both time and memory stay bounded for heavy users.
    # A reported adoption can refer to an earlier exposure outside this window.
    if not current:
        return {}, {"checked": 0, "truncated": False, "unmatched": 0}
    if adoptions:
        source = """knowledge_adoptions r LEFT JOIN learning_exposures e ON e.id=r.exposure_id
            AND e.project=r.project AND e.conversation=r.conversation AND e.host_epoch=r.host_epoch
            AND e.agent=r.agent AND e.assignment_id=r.assignment_id AND e.task_id=r.task_id
            AND e.task_revision=r.task_revision AND e.task_write_version=r.task_write_version
            AND e.execution_epoch=r.execution_epoch AND e.knowledge_id=r.knowledge_id
            AND e.knowledge_revision=r.knowledge_revision AND e.created<=r.created"""
        method = "e.method"
    else:
        source, method = "learning_exposures r", "r.method"
    rows = db.execute(
        f"SELECT r.knowledge_id,r.knowledge_revision,r.conversation,r.host_epoch,r.task_id,{method} "
        f"FROM {source} WHERE r.project=? AND r.created BETWEEN ? AND ? "
        "ORDER BY r.created DESC,r.rowid DESC LIMIT ?", (project, since, until, RECEIPT_LIMIT + 1))
    tasks = defaultdict(set)
    checked = unmatched = 0
    truncated = False
    for key, revision, chat, epoch, task, method in rows:
        if checked == RECEIPT_LIMIT:
            truncated = True
            break
        checked += 1
        if current.get(key) != revision:
            continue
        if method not in ("hook", "mcp") or not task or not chat:
            unmatched += 1
            continue
        # A child, another presentation method or a task edit adds no new task.
        tasks[key].add((chat, epoch, task))
    return tasks, {"checked": checked, "truncated": truncated, "unmatched": unmatched}


def _reason(issues, level, historical, tasks, reported):
    if _RISKS.intersection(issues):
        return "source_risk"
    if "source_problem_changed" in issues:
        return "source_changed"
    if any(i.endswith("_partial") or i.endswith("_unknown") for i in issues):
        return "incomplete_check"
    if level != "tool_success" and (reported or tasks >= 2):
        return "reference_in_use"
    if historical and tasks:
        return "historical_scope"
    if tasks >= 2:
        return "repeated_tool_success"
    if issues:
        return "definition_check"
    return None


def review_priority(db, project, since, until, items, *, truncated, examples):
    """Rank review leads. Display, reported use and counterexamples are separate signals."""
    current = {key: item["revision"] for key, item in items.items()}
    exposed, exposures = _receipts(db, project, since, until, current, adoptions=False)
    adopted, adoptions = _receipts(db, project, since, until, current, adoptions=True)
    leads = []
    for key, item in items.items():
        displays = exposed.get(key, set())
        reports = adopted.get(key, set())
        tasks = len(displays | reports)
        reason = _reason(item["issues"], item["validation_level"], item["historical_scope"], tasks, bool(reports))
        if reason:
            leads.append({**item, "reason": reason, "distinct_tasks": tasks, "exposed_tasks": len(displays),
                          "reported_adoption_tasks": len(reports),
                          "unresolved_counterexample": "unresolved_counterexample" in item["issues"]})
    leads.sort(key=lambda x: (_ORDER.index(x["reason"]), -x["reported_adoption_tasks"],
                             -x["distinct_tasks"], not x["historical_scope"], x["knowledge_id"]))
    reasons = Counter(item["reason"] for item in leads)
    return {"checked": len(items), "recommended": len(leads), "by_reason": dict(reasons),
            "sample": "checked_active_revisions", "receipt_limit_per_kind": RECEIPT_LIMIT,
            "exposures": exposures, "reported_adoptions": adoptions,
            "truncated": truncated or exposures["truncated"] or adoptions["truncated"],
            "examples": leads[:examples], "examples_truncated": len(leads) > examples}
