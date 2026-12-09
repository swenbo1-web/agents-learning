"""Disposable initialization receipt; authoritative records and schema stay unchanged."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
import time


# Cold initialization installs all three hosts' storage and indexes. Its lock
# budget is separate from the 1.5s allowance for ordinary SQLite operations:
# concurrent first openers should survive a slow, valid migration. Keep this
# finite and below the normal Hook's 10s outer deadline. Warm opens skip it.
INITIALIZATION_LOCK_TIMEOUT = 5.0
STORAGE_RECEIPT_LIMIT = 8
STORAGE_SCHEMA = 27


@contextmanager
def initialization_guard(runtime, timeout=INITIALIZATION_LOCK_TIMEOUT):
    """Wait finitely for exclusive bootstrap; acquiring it proves no readiness."""
    from .software_updates import _locked
    deadline = time.monotonic() + timeout
    while True:
        with _locked(runtime.home / ".runtime-initialization.lock") as acquired:
            if acquired:
                yield
                return
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise sqlite3.OperationalError("runtime initialization busy; retry")
        time.sleep(min(.02, remaining))


def _signature():
    from . import __version__
    from .knowledge_index import INDEX_VERSION
    from .work_memory import WORK_INDEX_VERSION
    return f"{__version__}:schema{STORAGE_SCHEMA}:knowledge{INDEX_VERSION}:work{WORK_INDEX_VERSION}:startup19"


def storage_ready(runtime):
    """Check one read snapshot; an external schema/index change invalidates every receipt."""
    runtime.db.execute("BEGIN")
    try:
        if runtime.db.execute("PRAGMA user_version").fetchone()[0] != STORAGE_SCHEMA:
            return False
        cookie = runtime.db.execute("PRAGMA schema_version").fetchone()[0]
        signature = _signature()
        receipt = runtime.db.execute(
            "SELECT signature,schema_cookie FROM runtime_storage_receipt WHERE id=1").fetchone()
        if not receipt or receipt[0] is None or receipt[1] != cookie:
            return False
        if receipt[0] != signature and not runtime.db.execute(
                "SELECT 1 FROM runtime_storage_ready_signatures WHERE signature=? AND schema_cookie=?",
                (signature, cookie)).fetchone():
            return False
        from .knowledge_index import INDEX_VERSION
        from .work_memory import WORK_INDEX_VERSION
        index = runtime.db.execute("SELECT version FROM knowledge_index_state WHERE id=1").fetchone()
        work = runtime.db.execute("SELECT version FROM work_index_state WHERE id=1").fetchone()
        return bool(index and index[0] == INDEX_VERSION and work and work[0] == WORK_INDEX_VERSION)
    except sqlite3.OperationalError as exc:
        # A missing or old disposable table is a cache miss, never proof that
        # initialization succeeded. Other database failures still reach callers.
        if "no such table" not in str(exc).lower() and "no such column" not in str(exc).lower():
            raise
        return False
    finally:
        runtime.db.rollback()


def ensure_host_scope(runtime):
    scope = runtime._session_scope()
    if runtime.db.execute("SELECT 1 FROM host_scopes WHERE scope=?", (scope,)).fetchone():
        return
    # First use of a new host really needs a write; ordinary opens don't.
    with runtime.transaction():
        runtime.db.execute("INSERT OR IGNORE INTO host_scopes(scope,epoch) "
                           "SELECT ?,epoch FROM host_state WHERE id=1", (scope,))


def _ensure_receipt_table(runtime, name, definition):
    expected = f"CREATE TABLE {name}({definition})"
    table = runtime.db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()
    if table and table[0] == expected:
        return
    if table:
        # Only these disposable caches belong to us. Never rebuild authority
        # tables or fabricate epochs as a side effect of receipt recovery.
        runtime.db.execute(f"DROP TABLE {name}")
    runtime.db.execute(expected)


def mark_storage_ready(runtime):
    if not runtime.db.in_transaction:
        raise RuntimeError("initialization receipt requires a write transaction")
    _ensure_receipt_table(runtime, "runtime_storage_receipt",
                          "id INTEGER PRIMARY KEY CHECK(id=1),signature TEXT NOT NULL,schema_cookie INTEGER NOT NULL")
    _ensure_receipt_table(runtime, "runtime_storage_ready_signatures",
                          "signature TEXT PRIMARY KEY NOT NULL,schema_cookie INTEGER NOT NULL")
    cookie = runtime.db.execute("PRAGMA schema_version").fetchone()[0]
    signature = _signature()
    # Old binaries still require the singleton. Keep their valid receipt when
    # this initializer didn't change its schema; this release has its own row.
    runtime.db.execute("INSERT INTO runtime_storage_receipt VALUES(1,?,?) "
                       "ON CONFLICT(id) DO UPDATE SET signature=excluded.signature,schema_cookie=excluded.schema_cookie "
                       "WHERE runtime_storage_receipt.schema_cookie IS NOT excluded.schema_cookie "
                       "OR runtime_storage_receipt.signature IS NULL",
                       (signature, cookie))
    runtime.db.execute("INSERT OR REPLACE INTO runtime_storage_ready_signatures VALUES(?,?)", (signature, cookie))
    runtime.db.execute("DELETE FROM runtime_storage_ready_signatures WHERE schema_cookie!=? OR rowid NOT IN ("
                       "SELECT rowid FROM runtime_storage_ready_signatures WHERE schema_cookie=? "
                       "ORDER BY rowid DESC LIMIT ?)", (cookie, cookie, STORAGE_RECEIPT_LIMIT))
