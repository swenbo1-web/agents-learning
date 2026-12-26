"""Bounded read-only signals before replacing a live export or Codex connection."""
from __future__ import annotations

from contextlib import closing
import os
from pathlib import Path
import sqlite3
import time

from .host_sessions import HOSTS, host_scope_key, scope_owns_conversation
from .install_update import safe_path
from .runtime import ContractError
from .runtime_storage import STORAGE_SCHEMA


LOOKBACK_SECONDS = 30 * 60
_MAX_SESSIONS = 4096
_MAX_WORKSPACES = 128
_COMMON = ("UserPromptSubmit", "PreToolUse", "PostToolUse", "SubagentStart")
_AG = ("AntigravityPreInvocation", "AntigravityPostInvocation", "AntigravityPublicWindow",
       "AntigravityPublicInput", "AntigravityPublicResponse", "AntigravityPreToolUse",
       "AntigravityPostToolUse", "AntigravityStop")


def _project(db, workspace):
    # Resolve registered parents by primary key. Worktree aliases sharing a
    # project also share the risk of interrupting an ongoing turn.
    # Never interpret a relative receipt against the installer's current directory.
    if not Path(workspace).is_absolute():
        return None
    # Runtime registers resolved paths. Windows may pass an 8.3 alias here.
    path = safe_path(workspace)
    for parent in (path, *path.parents):
        row = db.execute("SELECT project FROM project_paths WHERE path=?",
                         (os.path.normcase(str(parent)),)).fetchone()
        if row:
            return row[0]
    return None


def _observe(db, host, workspaces, deadline):
    if not 11 <= db.execute("PRAGMA user_version").fetchone()[0] <= STORAGE_SCHEMA:
        return "unknown", "unsupported_schema"
    if len(workspaces) > _MAX_WORKSPACES:
        return "unknown", "workspace_limit"
    projects = {_project(db, path) for path in workspaces}
    if None in projects:
        return "unknown", "unregistered_workspace"
    scope = host_scope_key(host)
    kinds = _COMMON + (_AG if host == "antigravity" else ("Stop", "Interrupt"))
    # Stop from a child, or a projected public AG response, does not establish
    # that the host has finished its root turn. Never load message/tool bodies.
    latest = f"""
        SELECT type, CASE WHEN type='AntigravityStop' THEN json_type(payload,'$.fullyIdle') END
        FROM events INDEXED BY events_scope
        WHERE project=? AND conversation=? AND created>=?
          AND type IN ({','.join('?' for _ in kinds)})
          AND (agent IS NULL OR type NOT IN ('Stop','Interrupt','AntigravityStop'))
        ORDER BY created DESC,rowid DESC LIMIT 1"""
    since = time.time() - LOOKBACK_SECONDS
    seen = set()
    # Unrelated projects and other default scopes must not exhaust a bound
    # installation's scan budget. The exact identity check remains shared.
    conditions, params = [], []
    if projects:
        conditions.append(f"project IN ({','.join('?' for _ in projects)})")
        params.extend(projects)
    if host == "codex":
        # Default Codex IDs lack a prefix. Exclude every reserved prefix,
        # including named Codex instances, before applying the session limit.
        for name in sorted(HOSTS):
            conditions.append("conversation NOT GLOB ?")
            params.append(name + ":*")
    else:
        conditions.append("conversation GLOB ?")
        params.append(scope + ":*")
    where = " WHERE " + " AND ".join(conditions)
    sessions = db.execute("SELECT project,conversation FROM session_projects" + where + " LIMIT ?",
                          (*params, _MAX_SESSIONS + 1))
    for index, (project, conversation) in enumerate(sessions):
        if index == _MAX_SESSIONS or time.monotonic() >= deadline:
            return "unknown", "scan_limit"
        if not scope_owns_conversation(scope, conversation):
            continue
        seen.add(project)
        row = db.execute(latest, (project, conversation, since, *kinds)).fetchone()
        if row and row[0] not in ("Stop", "Interrupt") and row[1] != "true":
            return "active", "open_turn_observed"
    if time.monotonic() >= deadline:
        return "unknown", "scan_limit"
    if not seen or not projects.issubset(seen):
        return "unknown", "no_host_sessions"
    return "quiet", "no_recent_open_turn"


def upgrade_activity(home, host, receipt):
    """Check the *old* bindings just before the switch, without taking a writer lock."""
    paths = receipt.get("workspaces") or ([receipt["workspace"]] if receipt.get("workspace") else [])
    # Codex's native plugin cache and an unbound DSH bundle can serve several
    # projects. A panel shortcut alone does not constrain hook delivery.
    if host == "codex":
        paths = []
    deadline = time.monotonic() + 1.5
    try:
        uri = (home / "runtime.sqlite3").as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=0.25, isolation_level=None)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            db.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
            db.execute("BEGIN")
            try:
                state, reason = _observe(db, host, paths, deadline)
            except sqlite3.DatabaseError as exc:
                # Some older SQLite builds reject the existing JSON indexes.
                # Keep this same read transaction, trust settings and deadline.
                from .storage_snapshot import load_legacy_json_catalog
                load_legacy_json_catalog(db, exc)
                state, reason = _observe(db, host, paths, deadline)
    except (OSError, sqlite3.Error, ContractError):
        state, reason = "unknown", "database_unavailable"
    return {"state": state, "reason": reason, "scope": "bound_projects" if paths else "host",
            "lookback_seconds": LOOKBACK_SECONDS}


def deferred_upgrade(host, activity):
    active = activity["state"] == "active"
    return {"status": "deferred", "target_host": host, "activity_check": activity,
            "reason": "recent_host_activity" if active else "activity_unavailable",
            "host_reload_required": False, "hook_review_required": False,
            "next_step": ("检测到近期未结束的会话。请等本轮结束后重新执行升级。"
                          if active else "无法确认会话状态。请核对数据目录和宿主状态后重试。")}


def codex_upgrade_check(home, *, offline_rollout=False):
    """Check the entire default host. A previous project's check is never reusable."""
    activity = upgrade_activity(home, "codex", {})
    if activity["state"] == "quiet":
        return {"status": "quiet", "activity_check": activity}
    if offline_rollout and activity["state"] == "unknown":
        # Explicit offline setup can precede the very first Hook. A busy,
        # inaccessible or incompatible database must still prevent a switch.
        empty = activity["reason"] == "no_host_sessions"
        if activity["reason"] == "database_unavailable":
            try:
                (home / "runtime.sqlite3").lstat()
            except FileNotFoundError:
                empty = True
            except OSError:
                pass
        if empty:
            return {"status": "offline", "activity_check": activity}
    return deferred_upgrade("codex", activity)
