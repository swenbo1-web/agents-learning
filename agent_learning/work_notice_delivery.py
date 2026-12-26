"""Bounded work notices and report grouping. Never cache source risks."""
from __future__ import annotations

import json
from functools import lru_cache
import math
import os
import re
import sqlite3
import time

from .context_storage import trim_owner_history

DEFER_SECONDS = 30
SCRATCH_DEFER_SECONDS = 180
_SCRATCH_PATH = re.compile(
    r"^(?:\.?(?:tmp|temp|scratch)|build/local|saved/(?:temp|tmp|[a-z][\w.-]{0,63}[-_]20[0-9]{6}))/",
    re.I)
_SCRATCH_LINK_LIMIT = 32
MAX_FILE_VIEWS = 4
_IDENTITY_RECEIPT = re.compile(
    r"identity:v2:([0-9a-f]{64}):([0-9a-f]{64}):([0-9]{1,19}):"
    rf"([0-9a-f]{{64}}(?:,[0-9a-f]{{64}}){{0,{MAX_FILE_VIEWS - 1}}})")
SOURCE_RISK_KINDS = frozenset({"capture_mismatch", "source_missing", "summary_source_changed",
                               "operation_conflict", "operation_denied",
                               "source_failed", "candidate_reference_risk", "published_knowledge_risk"})


def pending_source_risk(item):
    """Only a fresh, unacknowledged validity change reserves the risk lane."""
    return (item.get("_pending_source_risk") is True and item.get("_source_risk_kind") in SOURCE_RISK_KINDS)


def outside_workspace_only(item):
    """Classify only a fully enumerated set of out-of-scope file checks."""
    observation = item.get("file_observation") or {}
    files = item.get("files") or []
    if not files or item.get("files_count", len(files)) != len(files) or item.get("file_projection_incomplete"):
        return False
    if observation and (observation.get("reason") != "file_state_unverified"
                        or not observation.get("total_count") == observation.get("checked_count") == len(files)):
        return False
    return all(f.get("checkout_key") and f.get("current_version", {}).get("status") == "outside_workspace"
               for f in files)


def identity_receipt(token):
    """Parse only intact, bounded display receipts. They carry no file authority."""
    match = _IDENTITY_RECEIPT.fullmatch(token) if isinstance(token, str) else None
    if match:
        facts, task, epoch, views = match.groups()
        return facts, task, epoch, views.split(",")
    return None


def merge_identity_receipt(prior, token, observer):
    """Add a view only at delivery, keeping the proposed notice key immutable."""
    new = identity_receipt(token)
    if not new or new[3] != [observer]:
        return token
    old = identity_receipt(prior)
    if not old or old[:3] != new[:3]:
        return token
    views = [key for key in old[3] if key != observer] + [observer]
    return token.rsplit(":", 1)[0] + ":" + ",".join(views[-MAX_FILE_VIEWS:])


@lru_cache(maxsize=1)
def _unknown_file_fingerprints():
    from .runtime import digest
    return {digest(version): status
            for status in ("outside_workspace", "outside_scope", "unknown", "unavailable", "not_observed")
            for version in ({"status": status}, {"status": status, "content_hash": None})}


def _coherent_file_status(fingerprint, status, *, legacy=False):
    """A label cannot upgrade a fingerprint known to represent unknown scope."""
    known = _unknown_file_fingerprints().get(fingerprint) if isinstance(fingerprint, str) else None
    if known is not None:
        return known
    if status == "stat_observed":
        return status
    return None if legacy and status is None else "unknown"


def _file_views(state):
    views = state.get("views")
    if not isinstance(views, list) or len(views) > MAX_FILE_VIEWS:
        return {}
    valid = {}
    for entry in views:
        if not isinstance(entry, list) or len(entry) != 3:
            continue
        view, fingerprint, status = entry
        if isinstance(view, str) and re.fullmatch(r"[0-9a-f]{64}", view) and isinstance(fingerprint, str):
            valid[view] = {"fingerprint": fingerprint, "status": _coherent_file_status(fingerprint, status)}
    return valid


def canonical_file_states(value, *, baseline=None, primary=None, observer=None, retain_views=False):
    try:
        states = json.loads(value) if isinstance(value, str) else value
    except (ValueError, TypeError):
        return {}
    if not isinstance(states, dict) or len(states) > 32:
        return {}
    if baseline is not None and not isinstance(baseline, dict):
        return {}
    primary = primary if isinstance(primary, str) and re.fullmatch(r"[0-9a-f]{64}", primary) else None
    result = {}
    for key, state in states.items():
        if (isinstance(key, str) and re.match(r"^[0-9a-f]{64}:.+", key)
            and isinstance(state, dict) and isinstance(state.get("fingerprint"), str)
            and (baseline is None or state["fingerprint"] == baseline.get(
                key[65:] if primary and key.startswith(primary + ":") else key))):
            views = _file_views(state) if observer or retain_views else {}
            result[key] = dict(views.get(observer) or {"fingerprint": state["fingerprint"],
                "status": _coherent_file_status(state["fingerprint"], state.get("status"))})
            if retain_views and views:
                result[key]["views"] = [[view, state["fingerprint"], state["status"]] for view, state in views.items()]
    return result


def file_delivery_state(fingerprint, status, prior, observer):
    """Keep only recently displayed observations of this canonical file."""
    state = {"fingerprint": fingerprint, "status": status}
    views = _file_views(prior)
    if observer:
        views.pop(observer, None)
        views[observer] = state
    if views:
        state["views"] = [[view, fact["fingerprint"], fact["status"]]
                          for view, fact in list(views.items())[-MAX_FILE_VIEWS:]]
    return state


def displayed_file_baseline(runtime, project, conversation, agent, item, fallback, observer=None):
    """Read checkout identities actually retained at delivery, never infer a root."""
    try:
        row = runtime.db.execute("SELECT file_states,primary_checkout FROM work_file_check_schedule WHERE project=? "
            "AND conversation=? AND agent=? AND memory_id=?", (project, conversation, agent or "", item["memory_id"])).fetchone()
    except sqlite3.Error:
        row = None
    states = canonical_file_states(row[0], baseline=fallback, primary=row[1], observer=observer) if row else {}
    if not states:
        # Explicit qualified legacy keys retain their own identity. Relative
        # keys without a recorded original primary cannot be reinterpreted.
        return {key: value for key, value in (fallback or {}).items()
                if isinstance(key, str) and re.match(r"^[0-9a-f]{64}:.+", key)}
    previous, statuses = {}, {}
    for file in item.get("files", ()):
        if not isinstance(file, dict) or not file.get("checkout_key"):
            continue
        canonical = file["checkout_key"] + ":" + file.get("relative_path", "")
        state = states.get(canonical)
        if state:
            key = file_state_key(file, item.get("file_state"))
            previous[key], statuses[key] = state["fingerprint"], state["status"]
    item["_previous_file_status"] = statuses
    return previous


def file_state_key(file, state):
    """Primary legacy keys stay relative; linked facts retain checkout identity."""
    path = file.get("relative_path", file.get("path", ""))
    key = file.get("checkout_key")
    qualified = key + ":" + path if isinstance(key, str) and isinstance(path, str) else None
    return qualified if qualified is not None and qualified in (state or {}) else path


def visible_file_keys(card):
    """Only exact, fully displayed paths acknowledge their checkout's fact."""
    result = set()
    for file in (card or {}).get("files", ()):
        if isinstance(file, dict) and isinstance(file.get("path"), str):
            key = file.get("checkout_key")
            result.add(key + ":" + file["path"] if isinstance(key, str) else file["path"])
    return result


def patch_receipt_text(text):
    """Recognize a known acknowledgement in visible text, not source coverage.

    This classifier has no success, read-completeness or suppression meaning.
    A stored projection may match while its unobserved original has more text.
    """
    if not isinstance(text, str):
        return False
    lines = text.strip().splitlines()
    if lines and lines[0] == "Exit code: 0":
        lines.pop(0)
        if lines and re.fullmatch(r"Wall time: \d+(?:\.\d+)? seconds?", lines[0]):
            lines.pop(0)
        if lines and lines[0] == "Output:":
            lines.pop(0)
    return bool(len(lines) >= 2 and lines[0] == "Success. Updated the following files:"
                and all(re.fullmatch(r"[ADM] [^\r\n]+", line) for line in lines[1:]))


def install(runtime):
    runtime.db.execute("""CREATE TABLE IF NOT EXISTS work_notice_delivery(
        project TEXT NOT NULL,conversation TEXT NOT NULL,agent TEXT NOT NULL,
        scope TEXT NOT NULL,path_key TEXT NOT NULL,created REAL NOT NULL,
        PRIMARY KEY(project,scope,path_key))""")
    runtime.db.execute("CREATE INDEX IF NOT EXISTS work_notice_owner ON "
                       "work_notice_delivery(project,conversation,agent,created)")


def mark_file_transition(item, previous_files):
    """Compare the current observation with files actually shown to this owner."""
    item["_changed_file_paths"] = []
    item.pop("file_state_unverified", None)
    item.pop("_unverified_file_paths", None)
    item.pop("file_state_metadata_changed", None)
    item.pop("file_state_restored", None)
    item["_metadata_changed_file_paths"] = []
    item["_restored_file_paths"] = []
    item.pop("_unseen_file_paths", None)
    current = item.get("file_state")
    if not isinstance(previous_files, dict) or not previous_files or not isinstance(current, dict):
        if item.get("file_observation", {}).get("reason") == "file_identity_unavailable":
            item.update(file_state_changed=True, file_state_unverified=True, source_files_unverified=True)
        return item  # Missing observations cannot establish a restoration.
    changed = sorted(path for path, version in current.items()
                     if path in previous_files and previous_files[path] != version)
    item["_changed_file_paths"] = changed
    item["_unseen_file_paths"] = sorted(path for path in current if path not in previous_files)
    if changed:
        item["file_state_changed"] = True
        unverified = [file_state_key(file, current) for file in item.get("files", ())
                      if isinstance(file, dict) and file.get("version_unverified")
                      and file_state_key(file, current) in changed]
        if unverified:
            item["file_state_unverified"] = True
            item["_unverified_file_paths"] = sorted(set(unverified))
        for file in item.get("files", ()):
            if not isinstance(file, dict):
                continue
            key = file_state_key(file, current)
            version = file.get("current_version", {})
            if (key in changed and version.get("status") == "stat_observed"
                    and all(type(version.get(field)) is int and version[field] >= 0 for field in ("size", "mtime_ns"))):
                prior_status = _coherent_file_status(previous_files[key], item.get("_previous_file_status", {}).get(key), legacy=True)
                if prior_status not in {None, "stat_observed"}:
                    item["file_state_restored"] = True
                    item["_restored_file_paths"].append(key)
                else:
                    item["file_state_metadata_changed"] = True
                    item["_metadata_changed_file_paths"].append(key)
    else:
        item.pop("file_state_changed", None)
    if item.get("file_observation", {}).get("reason") == "file_identity_unavailable":
        item.update(file_state_changed=True, file_state_unverified=True, source_files_unverified=True)
    return item


def file_notice(item):
    return (item.get("file_state_changed") is True and not item.get("source_changed")
            and not item.get("file_state_restored") and not item.get("file_state_unverified")
            and item.get("_source_risk_kind") not in SOURCE_RISK_KINDS
            and item.get("state") in {"unknown", "reported", "model_reported", "succeeded", "call_completed"}
            and item.get("completion", "complete") == "complete"
            and not item.get("candidate_reference_risk") and not item.get("published_knowledge_risk") and not item.get("pending_counterexample_count")
            and ("_changed_file_paths" not in item or bool(item["_changed_file_paths"]))
            and not item.get("_unseen_file_paths")
            and not any(file.get("version_changed") is False for file in item.get("files", ())
                        if isinstance(file, dict) and ("_changed_file_paths" not in item
                            or file_state_key(file, item.get("file_state")) in item["_changed_file_paths"]))
            and isinstance(item.get("file_state"), dict) and bool(item["file_state"]))


def _single_write_target(item, *, states=("unknown",)):
    files = item.get("files", ())
    return (item.get("type") == "file_change" and item.get("state") in states
            and item.get("validation_level") == "tool_observed" and item.get("files_count") == len(files) == 1
            and files[0].get("relation") == "write_target")


def scratch_target(item):
    """Only ordinary, fully checked changes to one temporary write target."""
    if (not _single_write_target(item, states=("unknown", "succeeded", "call_completed"))
            or not file_notice(item) or item.get("file_projection_incomplete")
            or not item.get("file_observation", {}).get("complete")
            or item.get("_source_risk_kind") or not item.get("file_state_metadata_changed")):
        return None
    file = item["files"][0]
    return file if _SCRATCH_PATH.match(file.get("relative_path") or "") else None


def _scratch_writes(runtime, project, conversation, task, checkout, path):
    """Bounded evidence of a task-local scratch file, never proof of authorship.

    Require an unavailable -> observed pair followed by another edit. A
    different writer, incomplete operation or oversized history opts out.
    """
    rows = runtime.db.execute(
        "SELECT l.relation,l.version,e.rowid AS seq,e.id,e.type,e.operation,e.conversation,e.agent,"
        "e.assignment_id,e.task_id,e.task_revision,e.outcome,o.host_epoch,o.decision,o.observation,"
        "o.conflict,o.last_event FROM work_file_links l INDEXED BY work_files_target "
        "LEFT JOIN events e ON e.project=l.project AND e.id=l.event_id "
        "LEFT JOIN operations o ON o.project=l.project AND o.id=e.operation "
        "AND o.conversation=e.conversation AND o.task_id=e.task_id AND o.task_revision=e.task_revision "
        "AND o.agent IS e.agent AND o.assignment_id IS e.assignment_id "
        "WHERE l.project=? AND l.checkout_key=? AND l.path_key=? LIMIT ?",
        (project, checkout, os.path.normcase(path), _SCRATCH_LINK_LIMIT + 1)).fetchall()
    if not 4 <= len(rows) <= _SCRATCH_LINK_LIMIT:
        return set()
    epoch = runtime.session_epoch()
    posts, pending = set(), None
    for row in sorted(rows, key=lambda r: r["seq"] or 0):
        if row["relation"] == "read_target":
            continue
        if (row["relation"] != "write_target" or row["conversation"] != conversation
                or row["agent"] is not None or row["assignment_id"] is not None
                or row["task_id"] != task["id"] or row["task_revision"] != task["revision"]
                or not row["operation"] or row["host_epoch"] != epoch or row["conflict"] != 0
                or row["decision"] not in {"observed", "allowed"}
                or row["outcome"] not in {"unknown", "succeeded", "call_completed"}
                or row["observation"] not in {"unknown", "succeeded", "call_completed"}):
            return set()
        version = json.loads(row["version"])
        status = version.get("status") if isinstance(version, dict) else None
        if status == "stat_observed" and not all(type(version.get(k)) is int and version[k] >= 0
                                                  for k in ("size", "mtime_ns")):
            return set()
        if row["type"] == "PreToolUse" and not pending:
            if status != ("stat_observed" if posts else "unavailable"):
                return set()
            pending = row["operation"]
        elif (row["type"] == "PostToolUse" and row["operation"] == pending
              and row["last_event"] == row["id"] and status == "stat_observed"):
            posts.add(row["id"])
            pending = None
        else:
            return set()
    return posts if not pending and len(posts) >= 2 else set()


def _visible_write_recheck(item, card):
    """An exact, visible recheck can shorten wording but never acknowledge a change."""
    return (card.get("reference_status") == "file_recheck" and card.get("read_required") is True
            and card.get("memory_id") == item["memory_id"] and card.get("revision") == item["revision"]
            and card.get("file_version_changed") and not card.get("source_files_unverified")
            and len(card.get("files", ())) == 1 and card["files"][0].get("version_changed") is True
            and _single_write_target(item) and not item.get("_notice_members")
            and item.get("completion") == "complete" and not item.get("_source_risk_kind")
            and not item.get("pending_counterexample_count") and not item.get("file_projection_incomplete")
            and item["files"][0].get("current_version", {}).get("status") == "stat_observed")


def coalesce(items):
    """Identical changed-file facts share a warning; keep each visible ID.

    Unchanged companion files do not create a different fact. Source risks,
    restorations and incomplete observations keep their independent notices.
    """
    result = []
    for item in items:
        if not file_notice(item):
            result.append(item)
            continue
        facts = {path: item["file_state"][path] for path in item.get("_changed_file_paths", item["file_state"])}
        old = next((group for group in result if group.get("_notice_members")
            and len(group["_notice_members"]) < 4
            and group.get("state") == item.get("state")
            and group.get("validation_level") == item.get("validation_level")
            and (group["file_state"] == item["file_state"] or facts == {
                path: group["file_state"][path] for path in group.get("_changed_file_paths", group["file_state"])})), None)
        if old is not None:
            old["_notice_members"].append(item)
            old["_changed_file_paths"] = sorted(set(old.get("_changed_file_paths", old["file_state"])) | set(facts))
            for field in ("_metadata_changed_file_paths", "_restored_file_paths"):
                old[field] = sorted(set(old.get(field, ())) | set(item.get(field, ())))
        else:
            copy = dict(item, _notice_members=[item])
            result.append(copy)
    return result


def visible_exposures(items):
    """A card acknowledges only its complete visible file paths and member IDs."""
    result = []
    for item in items:
        for member in item.get("_notice_members", [item]):
            files = member.get("file_state")
            # An ordinary source index depends on its bounded observed files,
            # even when the preview decoration is omitted by the budget.
            # Change notices acknowledge only their complete displayed paths.
            visible_keys = item.get("_visible_file_paths")
            changed = bool(item.get("source_changed") or item.get("file_state_changed"))
            visible = ({path: version for path, version in files.items()
                        if not changed or visible_keys is None or path in visible_keys} if isinstance(files, dict) else None)
            selected_files = member.get("files", ())
            if changed and visible_keys is not None:
                selected_files = [file for file in selected_files if isinstance(file, dict)
                                  and file_state_key(file, files) in visible]
            result.append(dict(member, file_state=visible, files=list(selected_files)))
    return result


def recheck_identity(item, card, *, group_gaps=False):
    """Match complete file observations or equivalent pathless warning text.

    This is not a cooldown. Every source still has to qualify and its ID must
    fit. Compare even the hidden paths so that the next warning is independent
    of the order in which the first two paths were rendered.
    """
    if (not item.get("file_state_unverified") or item.get("completion") != "complete"
            or not item.get("source_version") or item.get("_same_exposed_source") is not True
            or item.get("source_changed") or item.get("_source_risk_kind") or item.get("_pending_source_risk")
            or item.get("candidate_reference_risk") or item.get("published_knowledge_risk")
            or item.get("pending_counterexample_count") or item.get("file_projection_incomplete")
            or item.get("_unseen_file_paths") or item.get("file_state_restored")
            or card.get("reference_role") != "source_update" or not card.get("source_files_unverified")
            or not card.get("read_required") or card.get("related_memories") or card.get("summary")):
        return None
    coverage, observation = item.get("coverage"), item.get("file_observation")
    if (group_gaps and item.get("_summary_gap") == "mixed" and isinstance(coverage, dict)
            and isinstance(observation, dict) and observation.get("reason") == "file_identity_unavailable"
            and identity_receipt(item.get("_uncertainty_token")) and card.get("file_version_changed")
            and item.get("_changed_file_paths") == item.get("_metadata_changed_file_paths")
            and len(item.get("_changed_file_paths") or ()) == 1 and len(card.get("files", ())) == 1):
        # Only the fully displayed stat transition is common. Other legacy
        # paths retain independent uncertainty tokens and never gain a baseline.
        path, = item["_changed_file_paths"]
        states = item.get("file_state") or {}
        matches = [f for f in item.get("files", ()) if file_state_key(f, states) == path]
        if (visible_file_keys(card) == {path} and len(matches) == 1 and matches[0].get("checkout_key")
                and not matches[0].get("version_unverified") and states.get(path)
                and matches[0].get("current_version", {}).get("status") == "stat_observed"):
            return ("identity_with_change", matches[0]["checkout_key"], states[path], coverage,
                    {k: v for k, v in card.items() if k not in {"memory_id", "revision"}})
    if (group_gaps and not card.get("files") and not item.get("_changed_file_paths")
            and not card.get("file_version_changed") and item.get("file_state_changed")
            and isinstance(observation, dict) and observation.get("reason") == "file_identity_unavailable"
            and str(item.get("_uncertainty_token")).startswith("identity:")
            and isinstance(coverage, dict) and item.get("type") in {"file_change", "work_summary", "public_summary"}
            and item.get("state") in {"unknown", "succeeded", "call_completed", "model_reported", "reported"}):
        # Share only the wording. No path identity or version is inferred.
        # Each unsuppressed member keeps its own uncertainty token.
        return ("identity_missing", item["type"], coverage.get("truncated"), coverage.get("full_original_available"),
                {k: v for k, v in card.items() if k not in {"memory_id", "revision"}})
    if (item.get("type") != "file_change" or item.get("validation_level") != "tool_observed"
            or item.get("state") not in {"unknown", "succeeded", "call_completed"}):
        return None
    states, files = item.get("file_state"), item.get("files")
    changed = item.get("_changed_file_paths")
    unverified = item.get("_unverified_file_paths") or []
    modified = item.get("_metadata_changed_file_paths") or []
    visible = visible_file_keys(card)
    if (not all(isinstance(v, dict) for v in (coverage, observation, states))
            or not isinstance(files, list) or not isinstance(changed, list)
            or coverage.get("truncated") or coverage.get("full_original_available") is not True
            or observation.get("reason") != "file_state_unverified"
            or not (len(states) == len(files) == observation.get("checked_count") == observation.get("total_count"))
            or not all(isinstance(file, dict) and file.get("checkout_key") for file in files)
            or not visible or len(visible) != len(card["files"]) or not visible.issubset(changed)
            or not unverified or set(changed) != set(unverified).union(modified)):
        return None
    if {file_state_key(file, states) for file in files} != states.keys():
        return None
    return ({k: v for k, v in card.items() if k not in {"memory_id", "revision"}}, states, files,
            changed, unverified, modified)


_REPORT_BOILERPLATE = re.compile(
    r"已经完成|本次任务|本轮任务|本次修改|当前项目|完成验证|已经确认|完成复核|公开工作说明"
    r"|\b(?:project|completed|verified|current|changes|review|report|tests|passed|failed|summary)\b")


def _report_topic(item, card):
    """First positions of bounded anchors in a visible, low-risk report."""
    coverage = item.get("coverage") or {}
    if (not isinstance(coverage, dict) or not item.get("_report_origin") or item.get("type") != "public_summary"
            or item.get("completion") != "complete" or coverage.get("truncated")
            or coverage.get("full_original_available") is not True
            or item.get("files") or item.get("files_count") or item.get("file_state") or item.get("reference_status")
            or item.get("_source_risk_kind") or item.get("_pending_source_risk") or item.get("pending_counterexample_count")
            or item.get("source_files_unverified") or item.get("file_projection_incomplete")
            or item.get("candidate_reference_risk") or item.get("published_knowledge_risk")
            or item.get("source_changed") or item.get("file_state_changed") or item.get("file_state_unverified")
            or item.get("reference_role") or item.get("_notice_members")
            or card.get("memory_id") != item["memory_id"] or card.get("revision") != item["revision"]
            or card.get("validation_level") != "reported" or card.get("state") != "reported"
            or not card.get("read_required") or set(card) - {
                "memory_id", "revision", "title", "summary", "state", "validation_level", "read_required"}):
        return {}
    text = _REPORT_BOILERPLATE.sub(" ", card["title"][:96].casefold())
    positions = {}
    for match in re.finditer(r"[a-z][a-z0-9_-]{4,}|(?=([\u4e00-\u9fff]{4}))", text):
        positions.setdefault(match[1] or match[0], match.start())
    return positions


def join_reports(item, card, delivered, lines, cost):
    """Share the envelope only. Preserve each distinct visible title and conclusion."""
    prefix = "[工作历史] "
    if not delivered or not item.get("_report_origin") or not lines or not lines[-1].startswith(prefix):
        return None
    previous = delivered[-1]
    if (not previous.get("_report_origin") or previous["_report_origin"] == item["_report_origin"]
            or previous.get("_notice_members") or previous["memory_id"] == item["memory_id"]):
        return None
    topic = _report_topic(item, card)
    if len(topic) < 2:
        return None
    from .runtime import encode
    first = json.loads(lines[-1][len(prefix):])
    prior = _report_topic(previous, first)
    shared = topic.keys() & prior.keys()
    # Two phrases may use the same letters or switch order. A single overlapping
    # match must not count twice, in either title.
    if not any(topic[a] + len(a) <= topic[b] and
               (prior[a] + len(a) <= prior[b] or prior[b] + len(b) <= prior[a])
               for a in shared for b in shared):
        return None
    other = {key: card[key] for key in ("memory_id", "revision", "title")}
    if card.get("summary"):
        other["summary"] = card["summary"]
    combined = prefix + encode(dict(first, related_memories=[other]))
    extra = len(combined) - len(lines[-1])
    if 0 < extra < cost:
        return -1, combined, extra, [previous, item]
    return None


def join_recheck(identity, item, card, delivered, lines, available):
    """Preview extending an already rendered warning. Commit only after all gates pass."""
    if identity is None:
        return None
    from .runtime import encode
    for offset, previous in enumerate(reversed(delivered), 1):
        if previous.get("_recheck_identity") != identity:
            continue
        members = previous.get("_notice_members", [previous])
        if len(members) >= 4 or any(m["memory_id"] == item["memory_id"] for m in members):
            continue
        combined = dict(card, memory_id=previous["memory_id"], revision=previous["revision"],
                        related_memories=[{"memory_id": m["memory_id"], "revision": m["revision"]}
                                          for m in [*members[1:], item]])
        if not card.get("files"):
            combined["recheck"] = "仅核对要引用的记录及其文件范围。"
        note = "[工作历史] " + encode(combined)
        # The contiguous work lines correspond one-to-one with delivered.
        extra = len(note) - len(lines[-offset])
        if 0 < extra <= available:
            return -offset, note, extra, [*members, item]
    return None


class FileNoticeGate:
    def __init__(self, runtime, project, conversation, agent, scope, delivery, *, workspace=None, fresh_query=None):
        from .work_files import checkout_key
        self.r, self.project, self.conversation, self.agent = runtime, project, conversation, agent or ""
        self.scope, self.delivery = scope, delivery
        self.observer_checkout = checkout_key(workspace) if workspace else None
        self._index_scope_computed, self._index_scope_value = False, None
        self._generation = None
        self._summary_gap_shown = None
        # Only for the current recall pass. Never promote an unverified
        # companion to an observed file or a durable presentation receipt.
        self.passive_summary_gaps = {}
        self._pathless_update_keys = None
        self._resolved_pathless_updates = []
        self._resolved_uncertainties = []
        self._scratch_sources = {}
        self.file_rotation = None
        self.fresh_query = fresh_query.casefold() if fresh_query is not None else None

    def _index_scope(self):
        """File-index frequency is not proof of persistent model coverage."""
        if not self._index_scope_computed:
            from .runtime import digest
            self._index_scope_computed = True
            if self.r.host in {"antigravity", "dsh"}:
                table = "antigravity_trajectories" if self.r.host == "antigravity" else "dsh_sessions"
                row = self.r.db.execute(f"SELECT generation,ambiguous FROM {table} WHERE project=? AND conversation=?",
                                       (self.project, self.conversation)).fetchone()
                if row is None or row["ambiguous"] or type(row["generation"]) is not int or row["generation"] < 1:
                    return None
                self._generation = row["generation"]
            self._index_scope_value = digest([self.scope, "file-index-v1", self._generation])
        return self._index_scope_value

    def _summary_gap_scope(self):
        # Task revisions and context compaction don't change this generic
        # warning. Use the same native generation check as file indexes.
        if (self.agent or self.delivery != "persistent" or not self.observer_checkout
                or self._index_scope() is None):
            return None
        from .runtime import digest
        return digest(["summary-gap-v1", self.conversation, self.observer_checkout,
                       self.r.host_scope, self.r.session_epoch(), self.r.host_epoch(), self._generation])

    def summary_gap_shown(self):
        """One lookup per snapshot. The delivery transaction uses a fresh gate."""
        if self._summary_gap_shown is None:
            try:
                scope = self._summary_gap_scope()
                self._summary_gap_shown = bool(scope and self._covered("summary-gap", scope, time.time()))
            except sqlite3.Error:
                self._summary_gap_shown = False
        return self._summary_gap_shown

    def record_summary_gap(self):
        """Only the wording was delivered. Never grant another ID a receipt."""
        try:
            scope = self._summary_gap_scope()
            if scope:
                self._record_keys(["summary-gap"], scope)
        except sqlite3.Error:
            pass  # A missing optional cache leaves individual reminders available.

    def _index_key(self, item, card):
        from .runtime import digest
        if (not protocol_only_file_summary(item) or item.get("state") not in {"call_completed", "succeeded", "reported", "model_reported"}
                or item.get("completion", "complete") != "complete" or not card.get("files")
                or card.get("read_required") is not True or card.get("reference_role") == "source_update"
                or item.get("source_changed") or item.get("file_state_changed") or item.get("source_files_changed")
                or item.get("candidate_reference_risk") or item.get("published_knowledge_risk")
                or item.get("pending_counterexample_count") or item.get("file_projection_incomplete")
                or item.get("coverage", {}).get("truncated") or not item.get("source_event_refs")
                or not item.get("source_version") or not item.get("file_state")):
            return None
        files = item.get("files", [])
        if not files or any(file.get("current_version", {}).get("status") != "stat_observed" for file in files):
            return None
        return "index:" + digest([item["memory_id"], item["revision"], item["source_version"], item["file_state"], card])

    def index_repeated(self, item, card):
        """Suppress only the same protocol-only file index in a verified boundary.

        Formal/candidate material, substantive file results and source-change
        warnings never use this cache. Ephemeral inputs still need knowledge.
        """
        try:
            key = self._index_key(item, card)
            scope = self._index_scope() if key else None
            if scope is None:
                return False
            row = self.r.db.execute("SELECT created FROM work_notice_delivery WHERE project=? AND scope=? AND path_key=?",
                                   (self.project, scope, key)).fetchone()
            return bool(row and type(row[0]) in (int, float) and math.isfinite(row[0]) and row[0] <= time.time())
        except (sqlite3.Error, ValueError, TypeError, KeyError):
            return False

    def record_index(self, item, card):
        """Called inside the delivery savepoint only after the whole card fits."""
        try:
            key = self._index_key(item, card)
            scope = self._index_scope() if key else None
            if scope is not None:
                self._record_keys([key], scope)
        except (sqlite3.Error, ValueError, TypeError, KeyError):
            pass

    @staticmethod
    def _stable_summary_failure(item, card):
        # An unchanged failed step in a mixed summary can share a pathless
        # recheck receipt. A newly reported failure always needs its own notice.
        return (item.get("_source_risk_kind") == "source_failed"
                and item.get("_same_exposed_source") is True and not item.get("_pending_source_risk")
                and item.get("type") == "work_summary" and item.get("state") == "model_reported"
                and not card.get("files") and not card.get("related_memories") and not card.get("summary"))

    @classmethod
    def _update_key(cls, item, card):
        """Identify a whole file-only notice and its current verified facts."""
        from .runtime import digest
        if (not item.get("file_state_changed")
                or not visible_file_keys(card).issubset(item.get("file_state") or {})
                or card.get("source_files_unverified")):
            return None
        restored, changed = (), ()
        if not card.get("files"):
            # A pathless reminder never acknowledges the file or its full card.
            restored = sorted(set(item.get("_restored_file_paths", ())))
            changed = sorted(set(item.get("_metadata_changed_file_paths", ())))
            if (not (restored or changed) or sorted(restored + changed) != sorted(item.get("_changed_file_paths", ()))
                    or item.get("_same_exposed_source") is not True or item.get("_unseen_file_paths")
                    or not item.get("file_observation", {}).get("complete") or item.get("_notice_members")
                    or card.get("read_required") is not True or bool(card.get("file_version_changed")) != bool(changed)
                    or card.get("related_memories") or card.get("summary")):
                return None
        identities = []
        for member in item.get("_notice_members", [item]):
            if (member.get("state") not in {"unknown", "reported", "model_reported", "succeeded", "call_completed"}
                    or member.get("completion", "complete") != "complete" or member.get("source_changed")
                    or (member.get("_source_risk_kind") in SOURCE_RISK_KINDS
                        and not cls._stable_summary_failure(member, card))
                    or member.get("candidate_reference_risk") or member.get("published_knowledge_risk")
                    or member.get("pending_counterexample_count") or member.get("file_projection_incomplete")
                    or member.get("file_state_unverified") or not member.get("source_version")
                    or not member.get("file_state")):
                return None
            facts = []
            for file in member.get("files", ()):
                if (file.get("current_version", {}).get("status") != "stat_observed"
                        or file.get("version_unverified") or not file.get("checkout_key")):
                    return None
                key = file_state_key(file, member["file_state"])
                version = member["file_state"].get(key)
                if not version:
                    return None
                facts.append((file["checkout_key"], file["relative_path"], version))
            if not facts:
                return None
            # Include observed companion files even if the output budget hides
            # them. A new unshown fact must remain eligible for its own notice.
            identities.append((member["memory_id"], member["revision"], member["source_version"],
                               sorted(set(facts))))
        if changed:
            return "changed:" + digest([card, identities, changed, restored])
        if restored:
            return "restored:" + digest([card, identities, restored])
        return digest([card, identities])

    @staticmethod
    def _observed_subset(item):
        observation = item.get("file_observation") or {}
        return (observation.get("reason") == "file_identity_unavailable"
                and 0 < len(item.get("file_state") or {}) == observation.get("checked_count")
                and not item.get("_unseen_file_paths"))

    @classmethod
    def _unverified_update_facts(cls, item, card, *, persistent_receipt=False):
        """Bind a recheck to every affected file, including mixed transitions."""
        paths = item.get("_unverified_file_paths") or ()
        partial = cls._observed_subset(item)
        stable_failure = persistent_receipt and cls._stable_summary_failure(item, card)
        if ((not paths and not partial) or not card.get("source_files_unverified") or card.get("read_required") is not True
                or item.get("source_changed") or (item.get("_source_risk_kind") in SOURCE_RISK_KINDS and not stable_failure)
                or item.get("candidate_reference_risk") or item.get("published_knowledge_risk")
                or item.get("pending_counterexample_count") or item.get("file_projection_incomplete")
                or item.get("completion", "complete") != "complete" or not item.get("source_version")
                or visible_file_keys(card).intersection(paths)):
            return None
        states = item.get("file_state") or {}
        transitions = set(item.get("_changed_file_paths", ()))
        if partial:
            # Only cache the shortened warning, never an acknowledgement of
            # the unidentified paths. The visible card may fit later.
            if (not transitions or not str(item.get("_uncertainty_token")).startswith("identity:")
                    or item.get("_pending_source_risk")):
                return None
        if partial or set(paths) != transitions:
            # Never shorten a mixed warning in ephemeral input. For a persistent
            # pathless card require the full set of verified and unavailable facts.
            observation = item.get("file_observation", {})
            verified = set(item.get("_metadata_changed_file_paths", ())) | set(item.get("_restored_file_paths", ()))
            covered = (observation.get("reason") == "file_state_unverified"
                       and (observation.get("total_count") == len(states) or observation.get("_observed_version")))
            if (not persistent_receipt or card.get("files") or item.get("_same_exposed_source") is not True
                    or not (partial or covered) or verified.intersection(paths) or verified.union(paths) != transitions):
                return None
        facts = {}
        for file in item.get("files", ()):
            if not isinstance(file, dict):
                return None
            path = file_state_key(file, states)
            if path in transitions:
                version = file.get("current_version")
                status = version.get("status") if isinstance(version, dict) else None
                expected = {"outside_workspace", "unavailable"} if path in paths else {"stat_observed"}
                if status not in expected or not file.get("checkout_key") or not states.get(path):
                    return None
                facts[path] = [file["checkout_key"], states[path]]
        return facts if set(facts) == transitions else None

    @classmethod
    def _unverified_update_key(cls, item, card):
        """Remember a displayed recheck, without acknowledging omitted file observations."""
        from .runtime import digest
        facts = cls._unverified_update_facts(item, card, persistent_receipt=True)
        if facts is None:
            return None
        if cls._observed_subset(item):
            facts = [item["_uncertainty_token"], facts]
        return "unverified:" + digest([card, item["revision"], item["source_version"], facts])

    def summary_uncertainty_token(self, item):
        """Identify a passive recheck, never acknowledge hidden paths or the summary text."""
        observation = item.get("file_observation") or {}
        if (self.delivery != "persistent" or self.r.host != "codex" or self.agent or not self.observer_checkout
                or item.get("type") != "work_summary" or item.get("state") != "model_reported"
                or item.get("validation_level") != "model_reported" or item.get("source_changed")
                or item.get("_pending_source_risk") or item.get("candidate_reference_risk")
                or item.get("published_knowledge_risk") or item.get("pending_counterexample_count")
                or observation.get("reason") != "file_state_unverified"
                or observation.get("total_count") != len(item.get("file_state") or {})
                or not item.get("_unverified_file_paths")
                or item["_unverified_file_paths"] != item.get("_changed_file_paths")):
            return None
        from .runtime import digest
        return "summary:" + digest([self.observer_checkout, self.r.host_instance,
            self.r.session_epoch(), self.r.host_epoch(), item["memory_id"], item["revision"],
            item["source_version"], item["_unverified_file_paths"], item["file_state"]])

    @classmethod
    def compact_ephemeral_unverified_warning(cls, item, card):
        """Keep a standalone recheck in ephemeral input, with one copy of its instruction."""
        if (card.get("reference_role") != "source_update" or card.get("files") or card.get("related_memories")
                or card.get("file_version_changed") or not card.get("file_state_changed") or not card.get("recheck")
                or cls._unverified_update_facts(item, card) is None):
            return card
        # No file path or changed version is being asserted. The warning, its
        # read requirement and its source identity must accompany this input.
        compact = dict(card, title="关联文件无法核实，使用前核对范围和可用性")
        compact.pop("recheck")
        compact.pop("file_state_changed")
        return compact

    def update_receipt(self, item, card):
        """Keep only the identical verified fact or read-required warning."""
        if (self.delivery != "persistent" or not self.observer_checkout
                or card.get("reference_role") != "source_update"):
            return None
        from .runtime import digest
        try:
            scope = self._index_scope()
            if scope is None:
                return None
            prefix = "file-update:" + digest(item["memory_id"]) + ":"
            version = self._update_key(item, card) or self._unverified_update_key(item, card)
            observed_version = item.get("file_observation", {}).get("_observed_version")
            if version and observed_version and not card.get("files"):
                kind, fingerprint = version.split(":", 1)
                version = kind + ":" + digest([fingerprint, observed_version])
            if version and version.startswith("unverified:") and not card.get("files"):
                # Persisted only with the exposure of a fully delivered pathless warning.
                token = self.summary_uncertainty_token(item)
                if token:
                    item["_uncertainty_token"] = token
            return scope, prefix, prefix + version if version is not None else None
        except (sqlite3.Error, ValueError, TypeError, KeyError):
            return None

    def update_repeated(self, receipt):
        try:
            return bool(receipt and receipt[2] and self._covered(receipt[2], receipt[0], time.time()))
        except sqlite3.Error:
            return False

    def repeated_outside_warning(self, item, card, receipt, task, context_epoch):
        """A manifest edit in this checkout cannot change a foreign file's visibility."""
        if (self.r.host != "codex" or self.agent or not task or not task.get("id")
                or not receipt or not receipt[2] or ":unverified:" not in receipt[2]
                or card.get("files") or card.get("related_memories") or not outside_workspace_only(item)
                or item.get("type") != "file_change" or item.get("state") != "unknown"
                or item.get("validation_level") != "tool_observed" or not item.get("_same_exposed_source")
                or item.get("_unseen_file_paths") or item.get("_source_risk_kind")):
            return False
        from .runtime import digest
        # The receipt already identifies the exact card, source version, and
        # every changed checkout/path. A new task, epoch or fuller card wins.
        token = "outside:" + digest([self.r.host_scope, self.r.session_epoch(), self.r.host_epoch(),
            self.observer_checkout, task["id"], task.get("revision"), context_epoch, receipt[2]])
        item["_uncertainty_token"] = token
        try:
            previous = self.r.db.execute("SELECT uncertainty_token FROM work_file_check_schedule "
                "WHERE project=? AND conversation=? AND agent=? AND memory_id=?",
                (self.project, self.conversation, self.agent, item["memory_id"])).fetchone()
            return bool(previous and previous[0] == token)
        except sqlite3.Error:
            return False

    def record_update(self, receipt):
        if receipt is None:
            return
        scope, prefix, key = receipt
        try:
            # Keep the latest communicated state only. A restoration or a new
            # invalidity notice allows a return to the earlier verified fact.
            self.r.db.execute("DELETE FROM work_notice_delivery WHERE project=? AND scope=? AND path_key LIKE ?",
                              (self.project, scope, prefix + "%"))
            if key is not None:
                self._record_keys([key], scope)
        except sqlite3.Error:
            pass  # Optional cache failure keeps normal warnings available.

    def resolve_pathless_update(self, item, prior=None):
        """An observed return to the delivered baseline ends a pathless warning."""
        if self.delivery != "persistent" or not self.observer_checkout:
            return
        observation = item.get("file_observation", {})
        verified = observation.get("complete")
        at_baseline = not item.get("file_state_changed") and (
            verified or observation.get("reason") == "file_state_unverified")
        if self._observed_subset(item) and not item.get("_changed_file_paths"):
            at_baseline = True  # Re-arm changes to known paths even if a different identity is still missing.
        if not verified and not at_baseline:
            return
        memory_id = item["memory_id"]
        # Full verification ends the gap, including tokens from older releases.
        if verified and prior:
            self._resolved_uncertainties.append((self.project, self.conversation, self.agent, memory_id, prior))
        from .runtime import digest
        try:
            scope = self._index_scope()
            if scope is None:
                return
            if self._pathless_update_keys is None:
                self._pathless_update_keys = {row[0].rsplit(":", 2)[0]: (row[0], row[1]) for row in self.r.db.execute(
                    "SELECT path_key,created FROM work_notice_delivery WHERE project=? AND scope=? "
                    "AND path_key GLOB 'file-update:*:*:*'", (self.project, scope))}
            receipt = self._pathless_update_keys.pop("file-update:" + digest(memory_id), None)
            if receipt and (at_baseline or verified and ":unverified:" in receipt[0]):
                self._resolved_pathless_updates.append((self.project, scope, *receipt))
        except sqlite3.Error:
            pass

    def record_resolved_updates(self):
        if self.file_rotation is not None:
            self.file_rotation.commit(automatic=True)
            self.file_rotation = None
        if not self._resolved_pathless_updates and not self._resolved_uncertainties:
            return
        try:
            # Recall uses a read snapshot. Apply resolution in the checked
            # delivery transaction, preserving receipts written since recall.
            self.r.db.executemany("DELETE FROM work_notice_delivery WHERE project=? AND scope=? AND path_key=? AND created=?",
                                  self._resolved_pathless_updates)
            self.r.db.executemany("UPDATE work_file_check_schedule SET uncertainty_token=NULL WHERE project=? "
                                  "AND conversation=? AND agent=? AND memory_id=? AND uncertainty_token=?",
                                  self._resolved_uncertainties)
        except sqlite3.Error:
            pass

    def annotate(self, item):
        """Use the trusted context owner, never an identity from a recall item."""
        previous = self.r.db.execute("SELECT source_version,file_state,method,delivery FROM work_exposures "
            "WHERE project=? AND conversation=? AND agent=? AND memory_id=?",
            (self.project, self.conversation, self.agent, item["memory_id"])).fetchone()
        item["_same_exposed_source"] = bool(previous and previous["source_version"] == item["source_version"])
        if previous is not None and not item["_same_exposed_source"]:
            item["source_changed"] = True
        item["_pending_source_risk"] = bool(previous and item.get("_source_risk_kind") in SOURCE_RISK_KINDS
                                             and previous["source_version"] != item["source_version"])
        fallback = json.loads(previous["file_state"]) if previous and previous["file_state"] else {}
        baseline = displayed_file_baseline(self.r, self.project, self.conversation, self.agent, item,
                                           fallback, self.observer_checkout)
        mark_file_transition(item, baseline)
        item.pop("_prior_file_version", None)
        if (item["_same_exposed_source"] and previous["method"] == "hook"
                and previous["delivery"] == "persistent" and len(baseline) == 1
                and _single_write_target(item)
                and (item.get("file_observation") or {}).get("complete") and file_notice(item)):
            item["_prior_file_version"] = baseline
        return item

    def concise_write_notice(self, item, card):
        """Shorten the wording only after this scope saw the preceding version."""
        prior = item.get("_prior_file_version")
        files = card.get("files", ())
        if (not prior or any(member.get("_prior_file_version") != prior or member["file_state"] != item["file_state"]
                             for member in item.get("_notice_members", ()))
                or not card.get("file_version_changed") or len(files) != 1
                or files[0].get("relation") != "write_target" or files[0].get("version_changed") is not True
                or visible_file_keys(card) != prior.keys()):
            return card
        if self.delivery != "persistent":
            return card
        try:
            scope = self._index_scope()
            if scope is None:
                return card
            path, version = next(iter(prior.items()))
            key = self._version_key(path, version)
            # A single memory's recheck says nothing about other members.
            recheck = self._recheck_key(item, key) if len(item.get("_notice_members", ())) <= 1 else None
            if not self._covered(key, scope, time.time(), recheck):
                return card
        except sqlite3.Error:
            return card
        # The top-level flags apply unambiguously to the single visible path.
        # Keep the original identity, evidence, read contract and coverage.
        path = {k: v for k, v in files[0].items() if k in ("path", "checkout_key")}
        result = dict(card, files=[path], title="写入目标的元数据再次变化，使用前请复核")
        result.pop("recheck", None)
        return result

    def _keys(self, item):
        from .runtime import digest
        if not file_notice(item):
            return []
        # A stable associated file has not received its own warning. Merged
        # cards retain every member's actual transition, including disjoint ones.
        paths = set()
        for member in item.get("_notice_members", [item]):
            if file_notice(member):
                paths.update(path for path in member.get("_changed_file_paths", member["file_state"])
                             if path in member["file_state"])
        return [digest(path) for path in sorted(paths)]

    def pending_groups(self, items):
        """Check each group after the preceding card has actually fitted.

        A shared version covers a file fact, never another memory's exposure.
        Regroup remaining members so a fully covered ID cannot be used as the
        representative of another member's still-pending file.
        """
        for group in coalesce(items):
            if "_notice_members" not in group:
                if not self.deferred(group):
                    yield group
                continue
            pending = (self._pending(member) for member in group["_notice_members"])
            yield from coalesce(member for member in pending if member is not None)

    def deferred(self, item):
        return self._pending(item) is None

    def defer_scratch(self, path, previous_version, task, event_id):
        """Batch passive stat changes only after an actual same-scope warning.

        Never advance an exposure here. The first eligible check after the
        fixed interval, a focused lookup or recovery sees the latest state.
        """
        if self.agent or self.delivery != "persistent" or not self.observer_checkout:
            return False
        try:
            scope = self._index_scope()
            if scope is None:
                return False
            receipt = self.r.db.execute("SELECT created FROM work_notice_delivery "
                "WHERE project=? AND scope=? AND path_key=?",
                (self.project, scope, self._version_key(path, previous_version))).fetchone()
            if not receipt or not 0 <= time.time() - receipt[0] < SCRATCH_DEFER_SECONDS:
                return False
            if path not in self._scratch_sources:
                if len(self._scratch_sources) >= 4:
                    return False
                self._scratch_sources[path] = _scratch_writes(
                    self.r, self.project, self.conversation, task, self.observer_checkout, path)
            return event_id in self._scratch_sources[path]
        except (sqlite3.Error, TypeError, ValueError):
            return False

    def _pending(self, item):
        if pending_source_risk(item):
            return item  # Ordinary file cooldowns cannot suppress a new validity warning.
        keys = self._keys(item)
        if not keys or self.delivery != "persistent":
            return item
        now = time.time()
        try:
            # Different old memories may all describe the same changed file.
            # This covers only an actually displayed file/version fact, never
            # the other memories' contents, source risks or exposure receipts.
            versions = self._version_facts(item)
            covered = self.covered_paths(versions)
            if covered:
                if len(covered) == len(versions):
                    return None
                # Keep the entire verified state for source revalidation.
                # The card and its receipt select only remaining paths.
                changed = set(item.get("_metadata_changed_file_paths", ())) - covered
                item = dict(item, _changed_file_paths=sorted(versions.keys() - covered),
                            _metadata_changed_file_paths=sorted(changed))
                keys = self._keys(item)
            for key in keys:
                row = self.r.db.execute("SELECT created FROM work_notice_delivery WHERE project=? AND scope=? AND path_key=?",
                                        (self.project, self.scope, key)).fetchone()
                if (row is None or type(row[0]) not in (int, float) or not math.isfinite(row[0])
                        or not 0 <= now - row[0] < DEFER_SECONDS):
                    return item
            return None
        except sqlite3.Error:
            return item

    def _version_facts(self, item):
        if not file_notice(item) or item.get("file_projection_incomplete"):
            return {}
        result = {}
        for member in item.get("_notice_members", [item]):
            if not file_notice(member) or member.get("file_projection_incomplete"):
                return {}
            files = {file_state_key(file, member["file_state"]): file for file in member.get("files", ())
                     if isinstance(file, dict)}
            for path in member.get("_changed_file_paths", member["file_state"]):
                version = member["file_state"].get(path)
                if (not isinstance(path, str) or not isinstance(version, str) or not version
                        or files.get(path, {}).get("current_version", {}).get("status") != "stat_observed"):
                    return {}  # Unknown observations never establish coverage.
                result[path] = version
        return result

    @staticmethod
    def _version_key(path, version):
        from .runtime import digest
        return "version:" + digest(path) + ":" + digest(version)

    @staticmethod
    def _recheck_key(item, key):
        from .runtime import digest
        # Same deletion prefix as version receipts, distinct from the exact
        # key used to suppress an already delivered transition.
        return key + ":recheck:" + digest(
            [item["memory_id"], item["revision"], item["source_version"]])

    def _version_keys(self, item):
        return {path: self._version_key(path, version) for path, version in self._version_facts(item).items()}

    def covered_paths(self, versions):
        """Return only exact file facts already shown in the current persistent scope."""
        if self.delivery != "persistent" or not versions:
            return set()
        try:
            scope = self._index_scope()
            if scope is None:
                return set()
            now = time.time()
            return {path for path, version in versions.items() if self._covered(self._version_key(path, version), scope, now)}
        except sqlite3.Error:
            return set()

    def _covered(self, key, scope, now, recheck=None):
        if recheck is None:
            rows = self.r.db.execute("SELECT created FROM work_notice_delivery WHERE project=? AND scope=? AND path_key=?",
                                     (self.project, scope, key))
        else:
            rows = self.r.db.execute("SELECT created FROM work_notice_delivery WHERE project=? AND scope=? AND path_key IN (?,?)",
                                     (self.project, scope, key, recheck))
        return any(type(row[0]) in (int, float) and math.isfinite(row[0]) and row[0] <= now for row in rows)

    def record(self, item, card=None):
        if self.delivery != "persistent":
            return
        keys = self._keys(item)
        visible = visible_file_keys(card)
        if card is not None:
            from .runtime import digest
            keys = [key for key in keys if key in {digest(path) for path in visible}]
        try:
            if keys:
                self._record_keys(keys, self.scope)
            versions = self._version_keys(item)
            # Any actually shown observation supersedes an older version fact,
            # including restoration, missing files and source-risk cards. Such
            # cards invalidate coverage but never establish ordinary coverage.
            observed = {path for member in item.get("_notice_members", [item])
                        for path in (member.get("file_state") or {})}
            version_scope = self._index_scope() if visible & observed else None
            if version_scope is not None:
                from .runtime import digest
                for path in visible & observed:
                    # Only the current communicated version is covered. A
                    # return to an earlier version remains a fresh transition.
                    prefix = "version:" + digest(path) + ":"
                    self.r.db.execute("DELETE FROM work_notice_delivery WHERE project=? AND scope=? AND path_key LIKE ?",
                                      (self.project, version_scope, prefix + "%"))
                    if path in versions:
                        self._record_keys([versions[path]], version_scope)
                    elif len(observed) == 1 and _visible_write_recheck(item, card):
                        key = self._version_key(path, item["file_state"][path])
                        self._record_keys([self._recheck_key(item, key)], version_scope)
        except sqlite3.Error:
            pass  # Optional cache failure keeps normal warnings available.

    def _record_keys(self, keys, scope):
        for key in keys:
            self.r.db.execute("INSERT OR REPLACE INTO work_notice_delivery VALUES(?,?,?,?,?,?)",
                             (self.project, self.conversation, self.agent, scope, key, time.time()))
        trim_owner_history(self.r.db, "work_notice_delivery", self.project,
                           self.conversation, self.agent, 256)


def protocol_only_file_summary(item):
    """Trim an empty protocol envelope from an automatic index, not its source."""
    if item.get("type") != "file_change":
        return False
    try:
        value = json.loads(item.get("summary", ""))
        return (isinstance(value, dict) and set(value) == {"error", "isError"}
                and value["error"] in ("", None) and value["isError"] is False)
    except (ValueError, TypeError):
        return False
