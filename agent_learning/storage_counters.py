"""Derived stored-byte totals that leave authoritative events unchanged."""
from __future__ import annotations

from contextlib import closing
import math
import sqlite3
import time

from .runtime import ContractError
from .runtime_storage import STORAGE_SCHEMA
from .workspace_links import open_workspace_link_view


_STATE = "storage_event_counter_state"
_BUCKETS = "storage_event_hour_counters"
_HOUR_SECONDS = 3600
_BATCH_ROWS = 1500
_REFRESH_SECONDS = 8.0
DEFAULT_REFRESH_ROWS = 25_000
MAX_REFRESH_ROWS = 100_000


def _hour(created):
    truncated = f"CAST({created}/{_HOUR_SECONDS} AS INTEGER)"
    return f"({truncated}-({created}<{truncated}*{_HOUR_SECONDS}))"


def _bytes(payload):
    return f"length(CAST({payload} AS BLOB))"


_UPSERT_BUCKET = (
    "ON CONFLICT(project,hour,type) DO UPDATE SET "
    "row_count=row_count+excluded.row_count,payload_bytes=payload_bytes+excluded.payload_bytes"
)


def _event_delta(alias, sign):
    # Scan progress is ordered by the stable event ID. Writes outside the
    # remaining unscanned interval must be reflected in the counters immediately.
    tracked = (f"EXISTS (SELECT 1 FROM {_STATE} WHERE id=1 AND "
               f"(complete=1 OR {alias}.id<=cursor OR {alias}.id>ceiling))")
    hour = _hour(f"{alias}.created")
    size = _bytes(f"{alias}.payload")
    sql = (f"INSERT INTO {_BUCKETS}(project,hour,type,row_count,payload_bytes) "
           f"SELECT {alias}.project,{hour},{alias}.type,{sign},{sign}*{size} "
           f"WHERE {alias}.id IS NOT NULL AND {tracked} {_UPSERT_BUCKET};")
    if sign < 0:
        sql += (f"DELETE FROM {_BUCKETS} WHERE project={alias}.project AND hour={hour} "
                f"AND type={alias}.type AND row_count=0;")
    return sql


def install_storage_counters(runtime):
    """Install the projection with an indexed ceiling lookup and no scan."""
    db = runtime.db
    db.execute(f"CREATE TABLE IF NOT EXISTS {_STATE}(id INTEGER PRIMARY KEY CHECK(id=1), "
               "cursor TEXT, ceiling TEXT, complete INTEGER NOT NULL CHECK(complete IN (0,1)))")
    db.execute(f"CREATE TABLE IF NOT EXISTS {_BUCKETS}(project TEXT NOT NULL,hour INTEGER NOT NULL, "
               "type TEXT NOT NULL,row_count INTEGER NOT NULL,payload_bytes INTEGER NOT NULL, "
               "PRIMARY KEY(project,hour,type)) WITHOUT ROWID")
    db.execute(f"INSERT OR IGNORE INTO {_STATE}(id,ceiling,complete) "
               "SELECT 1,ceiling,ceiling IS NULL FROM (SELECT (SELECT id FROM events "
               "WHERE id IS NOT NULL ORDER BY id DESC LIMIT 1) AS ceiling)")
    db.execute("CREATE TRIGGER IF NOT EXISTS storage_event_counter_insert AFTER INSERT ON events "
               f"BEGIN {_event_delta('new', 1)} END")
    db.execute("CREATE TRIGGER IF NOT EXISTS storage_event_counter_delete AFTER DELETE ON events "
               f"BEGIN {_event_delta('old', -1)} END")
    db.execute("CREATE TRIGGER IF NOT EXISTS storage_event_counter_update "
               "AFTER UPDATE OF id,project,type,created,payload ON events "
               "WHEN old.id IS NOT new.id OR old.project IS NOT new.project OR old.type IS NOT new.type "
               "OR old.created IS NOT new.created OR old.payload IS NOT new.payload "
               f"BEGIN {_event_delta('old', -1)} {_event_delta('new', 1)} END")


def _counter_state(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (_STATE,)).fetchone():
        return None
    return db.execute(f"SELECT cursor,ceiling,complete FROM {_STATE} WHERE id=1").fetchone()


def _has_untracked_null_id(db):
    # Older schemas permit NULL in a non-INTEGER primary key. Normal events
    # always have stable IDs, but direct/imported legacy rows may lack one.
    return db.execute("SELECT 1 FROM events WHERE id IS NULL LIMIT 1").fetchone() is not None


def _refresh_batch(db, cursor, ceiling, limit):
    condition, params = ("id<=?", (ceiling,)) if cursor is None else ("id>? AND id<=?", (cursor, ceiling))
    identifiers = db.execute(f"SELECT id FROM events WHERE {condition} ORDER BY id LIMIT ?",
                             (*params, limit + 1)).fetchall()
    count = min(limit, len(identifiers))
    complete = len(identifiers) <= limit
    if count:
        last = identifiers[count - 1][0]
        db.execute(
            f"INSERT INTO {_BUCKETS}(project,hour,type,row_count,payload_bytes) "
            f"SELECT project,{_hour('created')} AS hour,type,COUNT(*),COALESCE(SUM({_bytes('payload')}),0) "
            f"FROM events WHERE {condition} AND id<=? GROUP BY project,hour,type {_UPSERT_BUCKET}",
            (*params, last),
        )
        cursor = last
    db.execute(f"UPDATE {_STATE} SET cursor=?,complete=? WHERE id=1", (cursor, int(complete)))
    return count, complete


def refresh_storage_counters(home, *, max_rows=DEFAULT_REFRESH_ROWS, confirm=False,
                             host="codex", host_instance="default"):
    """Advance the shared projection by at most max_rows already-stored events."""
    if confirm is not True:
        raise ContractError("storage refresh requires --confirm")
    if type(max_rows) is not int or not 1 <= max_rows <= MAX_REFRESH_ROWS:
        raise ContractError(f"--max-rows must be an integer in 1..{MAX_REFRESH_ROWS}")
    with open_workspace_link_view(home, host=host, host_instance=host_instance) as view:
        database = (view.home / "runtime.sqlite3").resolve(strict=True)
    with closing(sqlite3.connect(database.as_uri() + "?mode=rw", uri=True,
                                 timeout=1, isolation_level=None)) as db:
        if db.execute("PRAGMA user_version").fetchone()[0] != STORAGE_SCHEMA or _counter_state(db) is None:
            raise ContractError("storage refresh requires a current initialized Runtime database")
        report = {"status": "partial", "scope": "shared_database", "processed_rows": 0, "complete": False}
        deadline = time.monotonic() + _REFRESH_SECONDS
        db.set_progress_handler(lambda: time.monotonic() >= deadline, 1000)
        while report["processed_rows"] < max_rows and time.monotonic() < deadline:
            try:
                db.execute("BEGIN IMMEDIATE")
                cursor, ceiling, complete = _counter_state(db)
                if _has_untracked_null_id(db):
                    db.rollback()
                    return {**report, "reason": "untracked_event_identity"}
                count = 0
                if not complete:
                    limit = min(max_rows - report["processed_rows"], _BATCH_ROWS)
                    count, complete = _refresh_batch(db, cursor, ceiling, limit)
                db.commit()
            except sqlite3.OperationalError as exc:
                db.set_progress_handler(None, 0)
                db.rollback()
                message = str(exc).lower()
                if "locked" in message or "busy" in message:
                    return {**report, "reason": "database_busy"}
                if message == "interrupted":
                    return {**report, "reason": "query_budget_exceeded"}
                raise ContractError("storage refresh query failed") from exc
            report["processed_rows"] += count
            if complete:
                return {**report, "status": "complete", "complete": True}
        report["reason"] = "row_limit" if report["processed_rows"] == max_rows else "query_budget_exceeded"
        return report


def read_event_counters(db, project, cutoff):
    """Return exact totals and rolling counts, or let the reader scan legacy data."""
    state = _counter_state(db)
    if not state or not state[2] or _has_untracked_null_id(db):
        return None
    hour = math.floor(cutoff / _HOUR_SECONDS)
    hour_start = hour * _HOUR_SECONDS
    at_boundary = cutoff == hour_start
    recent_start = hour if at_boundary else hour + 1
    rows = [dict(row) for row in db.execute(
        f"SELECT type, SUM(row_count) AS rows, SUM(payload_bytes) AS payload_bytes, "
        f"SUM(CASE WHEN hour>=? THEN row_count ELSE 0 END) AS recent_rows, "
        f"SUM(CASE WHEN hour>=? THEN payload_bytes ELSE 0 END) AS recent_payload_bytes "
        f"FROM {_BUCKETS} WHERE project=? GROUP BY type ORDER BY payload_bytes DESC,type",
        (recent_start, recent_start, project),
    )]
    if at_boundary:
        return rows, None

    # events_scope can seek each conversation's cutoff hour without walking
    # its history. The recursive seeks enumerate conversations via that index.
    try:
        edge = db.execute(
            "WITH RECURSIVE conversations(name) AS ("
            "SELECT (SELECT conversation FROM events INDEXED BY events_scope WHERE project=? "
            "ORDER BY conversation LIMIT 1) UNION ALL "
            "SELECT (SELECT conversation FROM events INDEXED BY events_scope WHERE project=? "
            "AND conversation>conversations.name ORDER BY conversation LIMIT 1) "
            "FROM conversations WHERE name IS NOT NULL) "
            f"SELECT e.type,COUNT(*),COALESCE(SUM({_bytes('e.payload')}),0) "
            "FROM conversations c CROSS JOIN events e INDEXED BY events_scope "
            "WHERE e.project=? AND e.conversation=c.name AND e.created>=? AND e.created<? GROUP BY e.type",
            (project, project, project, cutoff, hour_start + _HOUR_SECONDS),
        ).fetchall()
    except sqlite3.OperationalError as exc:
        if str(exc).lower() != "interrupted":
            raise
        return rows, "query_budget_exceeded"
    recent = {kind: (count, size) for kind, count, size in edge}
    for row in rows:
        count, size = recent.get(row["type"], (0, 0))
        row["recent_rows"] += count
        row["recent_payload_bytes"] += size
    return rows, None
