"""Bounded metadata for newly assembled context, never reading or token receipts."""
from __future__ import annotations

import json
import time
import uuid

from .context_storage import trim_owner_history

MAX_OUTPUTS = 256


def install(runtime):
    runtime.db.execute("""CREATE TABLE IF NOT EXISTS context_output_observations(
        id TEXT PRIMARY KEY,project TEXT NOT NULL,conversation TEXT NOT NULL,agent TEXT NOT NULL,
        host_scope TEXT NOT NULL,session_epoch INTEGER NOT NULL,scope TEXT NOT NULL,
        task_id TEXT NOT NULL,task_revision INTEGER NOT NULL,assignment_id TEXT NOT NULL,
        context_epoch INTEGER NOT NULL,delivery TEXT NOT NULL,output_chars INTEGER NOT NULL,
        output_digest TEXT NOT NULL,cards TEXT NOT NULL,created REAL NOT NULL)""")
    runtime.db.execute("CREATE INDEX IF NOT EXISTS context_output_owner ON "
                       "context_output_observations(project,conversation,agent,created)")


def _file_state_digest(card, item):
    """Fingerprint only verified file metadata behind this exact rendered notice."""
    from .runtime import digest
    from .work_notice_delivery import file_state_key, visible_exposures, visible_file_keys

    paths = visible_file_keys(card)
    if not item or not item.get("file_state_changed") or not paths or paths != item.get("_visible_file_paths"):
        return None
    # Reuse the renderer's final selection after member and path trimming. A
    # fresh stat here could describe a later edit than the one that was shown.
    members = visible_exposures([item])
    shown = [card, *card.get("related_memories", ())]
    if ([(m["memory_id"], m["revision"]) for m in members] !=
            [(m["memory_id"], m["revision"]) for m in shown]):
        return None
    facts = {}
    for member in members:
        if card.get("source_files_unverified"):
            # A missing identity elsewhere in the summary does not invalidate
            # metadata for a fully shown, independently checked transition.
            if (member.get("file_observation", {}).get("reason") != "file_identity_unavailable"
                    or not card.get("file_version_changed") or member.get("source_changed")
                    or paths != set(member.get("_metadata_changed_file_paths", ()))
                    or paths != set(member.get("_changed_file_paths", ()))):
                return None
        states = member.get("file_state")
        if not states or set(states) != paths or member.get("file_projection_incomplete"):
            return None
        covered = set()
        for file in member["files"]:
            key = file_state_key(file, states)
            version = file.get("current_version") or {}
            if (not file.get("checkout_key") or file.get("version_unverified")
                    or version.get("status") != "stat_observed"
                    or not all(type(version.get(k)) is int and version[k] >= 0 for k in ("size", "mtime_ns"))
                    or states.get(key) != digest(version)):
                return None
            fact = (file["checkout_key"], file["relative_path"], states[key])
            if facts.setdefault(key, fact) != fact:
                return None
            covered.add(key)
        if covered != paths:
            return None
    return digest(sorted(facts.values()))


def describe(output, *, work_delivered=()):
    """Parse only complete rendered JSON cards, without retaining their text."""
    from .runtime import digest
    if not isinstance(output, str) or not output:
        return None
    cards = []
    work_items = iter(work_delivered)
    # Only the renderer's newline separates cards. JSON strings may contain
    # Unicode paragraph separators that str.splitlines would also split.
    for line in output.split("\n"):
        start = line.find("{")
        if start < 0:
            continue
        try:
            value = json.loads(line[start:])
        except (ValueError, TypeError):
            continue
        if not isinstance(value, dict):
            continue
        if value.get("memory_id") and line.startswith("[工作历史] "):
            channel, identity = "work", value["memory_id"]
            work_item = next(work_items, None)
            kind = value.get("reference_role")
            if kind == "source_update":
                kind = ("source_update" if value.get("source_changed") or value.get("published_knowledge_risk")
                        else "file_update")
            elif kind != "task_handoff":
                kind = "work_summary" if value.get("summary") else "work_index"
        elif value.get("knowledge_id") and start == 0:
            channel, identity, kind = "formal", value["knowledge_id"], "formal"
        elif value.get("candidate_id") and line.startswith("[待定参考"):
            channel, identity, kind = "candidate", value["candidate_id"], "candidate"
        else:
            continue
        card = {"channel": channel, "kind": kind, "item_id": identity,
                "revision": value.get("revision", value.get("reference_version")),
                "chars": len(line), "digest": digest(line),
                "member_count": 1 + len(value.get("related_memories", []))}
        if channel == "formal" and value.get("reference_role") == "task_focus" and value.get("read_required"):
            card["reference_role"] = "task_focus"
        if kind == "file_update":
            if value.get("source_files_unverified"):
                observation = work_item.get("file_observation") if isinstance(work_item, dict) else None
                # Only an allowlisted distinction, never a path, tool message
                # or a fingerprint pretending that unknown metadata matched.
                identity_missing = (isinstance(observation, dict) and
                                    observation.get("reason") == "file_identity_unavailable")
                from .work_notice_delivery import outside_workspace_only
                card["file_warning"] = ("identity_missing" if identity_missing else
                                        "outside_workspace" if outside_workspace_only(work_item or {}) else "unverified")
            try:
                state = _file_state_digest(value, work_item)
            except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
                state = None  # Incomplete diagnostics still retain the original text fingerprint.
            if state:
                card["file_state_digest"] = state
        for key in ("state", "validation_level", "read_required", "source_coverage", "source_health",
                    "knowledge_tier", "maturity", "current_tool_success"):
            if key in value:
                card[key] = value[key]
        cards.append(card)
    return {"output_chars": len(output), "output_digest": digest(output), "cards": cards}


def record(owner, observation):
    """Use the caller's optional short transaction; never participate in gating."""
    from .runtime import encode
    owner.r.db.execute("INSERT INTO context_output_observations VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (str(uuid.uuid4()), owner.project, owner.conversation, owner.agent, owner.observed_host_scope,
         owner.observed_session_epoch, owner.scope, owner.observed_task_id, owner.observed_task_revision,
         owner.observed_assignment_id, owner.observed_context_epoch, owner.delivery,
         observation["output_chars"], observation["output_digest"], encode(observation["cards"]), time.time()))
    trim_owner_history(owner.r.db, "context_output_observations", owner.project,
                       owner.conversation, owner.agent, MAX_OUTPUTS)
