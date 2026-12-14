"""Narrow SQLite contention rules; never interpret other failures as retryable."""
from __future__ import annotations

from contextlib import contextmanager, nullcontext
import sqlite3
from time import monotonic


# A live host gives these callbacks 10 s including process start and output.
# Spend at most one window on writer admission. SQLite's timer is approximate.
_HOOK_WRITE_MS = 4500
_REPLAY_WRITE_MS = 700


@contextmanager
def hook_writes(runtime, event, *, replay=False):
    """One monotonic deadline per synchronous callback on this Runtime.

    A native adapter may enter the common hook again. Never give the inner
    entry a fresh allowance, and never leave it installed for the next call.
    """
    if (event == "Interrupt" and not replay) or getattr(runtime, "_hook_write_deadline", None) is not None:
        yield
        return
    limit = _REPLAY_WRITE_MS if replay else _HOOK_WRITE_MS
    runtime._hook_write_deadline = monotonic() + limit / 1000
    try:
        yield
    finally:
        del runtime._hook_write_deadline


def transaction_wait(runtime, *, event_write):
    """Give native events and receipts the unused window. Only cap other writes."""
    deadline = getattr(runtime, "_hook_write_deadline", None)
    if deadline is None:
        return nullcontext()
    remaining = max(0, int((deadline - monotonic()) * 1000))
    if not event_write and runtime.db.execute("PRAGMA busy_timeout").fetchone()[0] <= remaining:
        # Preserve shorter waits, including zero-wait optional caches.
        return nullcontext()
    return busy_timeout(runtime.db, remaining)


def is_busy_error(error):
    """Recognize only SQLite BUSY/LOCKED, including Python 3.10 exceptions."""
    if not isinstance(error, sqlite3.OperationalError):
        return False
    code = getattr(error, "sqlite_errorcode", None)
    if isinstance(code, int):
        return code & 255 in {5, 6}
    return str(error).lower().startswith((
        "database is locked", "database table is locked", "database schema is locked"))


def knowledge_busy_response(operation, error):
    """One public read-error contract for MCP and the native DSH adapter."""
    if operation not in {"knowledge_search", "knowledge_read"} or not is_busy_error(error):
        return None
    return {"status": "error", "error": "database_busy", "retryable": True,
            "operation": operation,
            "message": "Local knowledge storage is busy. Retry this read after the current write finishes."}


@contextmanager
def busy_timeout(database, milliseconds):
    """Temporarily change this connection's wait without changing its transaction."""
    if type(milliseconds) is not int or milliseconds < 0:
        raise ValueError("busy timeout must be a nonnegative integer")
    previous = database.execute("PRAGMA busy_timeout").fetchone()[0]
    database.execute(f"PRAGMA busy_timeout={milliseconds}")
    try:
        yield
    finally:
        database.execute(f"PRAGMA busy_timeout={int(previous)}")
