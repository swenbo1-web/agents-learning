"""Durable local wake hints; never an execution or model-call permission."""
from __future__ import annotations

import time


# A launcher has one initial wake interval to acknowledge its reservation.
# Older copies stored the entire run allowance even before a worker started.
STARTUP_SECONDS = 30
WORKER_DEADLINE_SQL = (
    f"CASE WHEN state='reserved' THEN MIN(lease_until,created+{STARTUP_SECONDS}) ELSE lease_until END"
)


def install(runtime):
    runtime.db.execute("""CREATE TABLE IF NOT EXISTS scheduler_wake_requests(
        project TEXT NOT NULL,host_scope TEXT NOT NULL,session_epoch INTEGER NOT NULL,
        governance_epoch INTEGER NOT NULL,event_id TEXT NOT NULL,workspace TEXT NOT NULL,
        created REAL NOT NULL,next_try REAL NOT NULL DEFAULT 0,attempts INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(project,host_scope))""")


def _enabled(runtime, project):
    cfg = runtime.config["scheduler"]
    if not cfg["enabled"]:
        return False
    from .admin_control import admission_enabled
    from .phase_review import scope
    # A local hint only needs switches. Resolving executors here would repeat
    # filesystem/CLI checks inside every prompt and the read-only status view.
    return scope(runtime, project) is not None and (cfg["auto_release"] or cfg["sync_enabled"]
        or runtime.admin_policy(project)["enabled"] and admission_enabled(runtime, project))


def request(runtime, project, event_id, workspace, conversation):
    """Register with the original Stop transaction, before optional projections."""
    if not _enabled(runtime, project):
        return
    event = runtime.db.execute("SELECT * FROM events WHERE project=? AND id=? AND conversation=? "
        "AND type='Stop' AND agent IS NULL", (project, event_id, conversation)).fetchone()
    if event is None or not event["task_id"] or event["task_status"] != "delivered":
        return
    # Fast handoff is for a genuinely armed delivery, not an ordinary reply or
    # a legacy queue probe whose executor may be unavailable. Capture/seal may
    # still fail after this point; the exact original boundary remains pinned.
    phase = runtime.db.execute("SELECT id FROM review_phases WHERE project=? AND host_scope=? AND conversation=? "
        "AND task_id=? AND task_revision=? AND delivery_version=? AND state='awaiting_stop' "
        "AND session_epoch=? AND governance_epoch=? AND start_time<=?", (project, runtime._session_scope(),
        conversation, event["task_id"], event["task_revision"], event["task_write_version"],
        runtime.session_epoch(), runtime.host_epoch(), event["created"])).fetchone()
    from .phase_turns import matches_receipt
    if phase is None or not matches_receipt(runtime, phase["id"], event_id):
        return
    runtime.db.execute("INSERT INTO scheduler_wake_requests VALUES(?,?,?,?,?,?,?,0,0) "
        "ON CONFLICT(project,host_scope) DO UPDATE SET session_epoch=excluded.session_epoch,"
        "governance_epoch=excluded.governance_epoch,event_id=excluded.event_id,workspace=excluded.workspace,"
        "created=excluded.created,next_try=0,attempts=0 WHERE event_id!=excluded.event_id",
        (project, runtime._session_scope(), runtime.session_epoch(), runtime.host_epoch(),
         event_id, str(workspace), time.time()))


def pending(runtime, project):
    if not runtime.config["scheduler"]["enabled"]:
        return None
    row = runtime.db.execute("SELECT * FROM scheduler_wake_requests WHERE project=? AND host_scope=? "
        "AND session_epoch=? AND governance_epoch=?", (project, runtime._session_scope(),
        runtime.session_epoch(), runtime.host_epoch())).fetchone()
    return row if row is not None and _enabled(runtime, project) else None


def reserve_attempt(runtime, project, *, event_id=None):
    """A finite cooldown also covers a launcher dying before worker acknowledgement."""
    row = pending(runtime, project)
    if row is None:
        return None
    if event_id is not None:
        from .review_evidence import available_event_sql
        if row["event_id"] != event_id or not runtime.db.execute(
                "SELECT 1 FROM events e WHERE project=? AND id=? AND " + available_event_sql("e"),
                (project, event_id)).fetchone():
            return False
    now = time.time()
    if row["next_try"] > now:
        return False
    if runtime.db.execute(f"SELECT 1 FROM scheduler_worker WHERE host_epoch=? AND {WORKER_DEADLINE_SQL}>?",
                          (runtime.host_epoch(), now)).fetchone():
        return False  # A busy lease is not a failed launch or a new retry cost.
    delay = min(300, STARTUP_SECONDS * 2 ** min(row["attempts"], 4))
    runtime.db.execute("UPDATE scheduler_wake_requests SET attempts=attempts+1,next_try=? "
        "WHERE project=? AND host_scope=? AND event_id=?", (now + delay, project,
        row["host_scope"], row["event_id"]))
    return True


def acknowledge(runtime, project):
    """Keep the coalesced wake available while a Stop in this scope is unresolved."""
    from .review_evidence import available_event_sql
    identity = (project, runtime._session_scope(), runtime.session_epoch(), runtime.host_epoch())
    key = "project=? AND host_scope=? AND session_epoch=? AND governance_epoch=?"
    if not runtime.db.execute("SELECT 1 FROM scheduler_wake_requests WHERE " + key, identity).fetchone():
        return
    remaining = runtime.db.execute("SELECT q.event_id,q.workspace FROM phase_seal_requests q "
        "JOIN review_phases p ON p.id=q.phase_id AND p.project=q.project "
        "JOIN events e ON e.project=q.project AND e.id=q.event_id "
        "WHERE q.project=? AND q.host_scope=? AND q.session_epoch=? AND q.governance_epoch=? "
        "AND p.state='awaiting_stop' AND " + available_event_sql("e") +
        " ORDER BY q.next_try,q.created LIMIT 1", identity).fetchone()
    if remaining:
        runtime.db.execute("UPDATE scheduler_wake_requests SET event_id=?,workspace=? WHERE " + key +
                           " AND event_id!=?", (remaining["event_id"], remaining["workspace"], *identity, remaining["event_id"]))
    else:
        runtime.db.execute("DELETE FROM scheduler_wake_requests WHERE " + key, identity)
