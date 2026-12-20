"""Lossless compressed snapshots of the shared store, kept local by default."""
from __future__ import annotations

from contextlib import closing
import gzip
from hashlib import sha256
import os
from pathlib import Path
import sqlite3
from string import hexdigits
from tempfile import TemporaryDirectory
import time
import zlib

from .runtime import ContractError
from .runtime_storage import STORAGE_SCHEMA
from .storage_compression import compression_for, compression_reader, compression_writer
from .storage_paths import require_no_sqlite_companions
from .workspace_links import open_workspace_link_view


_BLOCK = 1024 * 1024
_SQLITE_HEADER = b"SQLite format 3\0"
_MAX_RESTORED_BYTES = 16 * 1024 ** 3
_BACKUP_SECONDS = 300
_CORE_COLUMNS = {
    "projects": {"id"},
    "project_paths": {"path", "project"},
    "events": {"id", "project", "conversation", "type", "outcome", "payload", "created"},
    "tasks": {"id", "project", "conversation", "revision", "goal", "scope", "status"},
    "knowledge": {"id", "project", "revision", "body"},
    "active": {"id", "project", "revision"},
}
# SQLite bundled with Python 3.10 on Windows treats these JSON functions as
# unsafe in expression indexes. Match the complete definitions, including the
# indexed table and partial predicate, before checking their physical pages.
_LEGACY_JSON_INDEXES = {
    "candidate_reference_title": (
        "candidates", "ON candidates(project,lower(trim(json_extract(body,'$.title'))),status)"),
    "knowledge_publication_title": (
        "knowledge", "ON knowledge(project,CASE WHEN json_valid(body) THEN lower(trim(json_extract(body,'$.title'))) END)"),
    "outbox_knowledge_state": (
        "outbox", "ON outbox(project,json_extract(payload,'$.knowledge_id'),state,write_outcome) WHERE json_valid(payload)"),
    "review_receipts_candidate_origin": (
        "review_receipts", "ON review_receipts(project,json_extract(response,'$.candidate_id'),created DESC) WHERE decision='candidate'"),
    "work_public_message": (
        "work_memories", "ON work_memories(project,conversation,json_extract(body,'$.public_message_id')) WHERE json_valid(body)"),
}
_LEGACY_VIRTUAL_TABLES = {
    "candidate_reference_fts": "project UNINDEXED,candidate_id UNINDEXED,text,tokenize='trigram'",
    "knowledge_fts": "project UNINDEXED,id UNINDEXED, revision UNINDEXED,text",
    "work_memory_fts": "project UNINDEXED,id UNINDEXED,text",
}


def _target(destination, suffix, *, reserve_runtime=False):
    path = Path(destination).expanduser().absolute()
    if (path.suffix.lower() != suffix or os.path.lexists(path) or not path.parent.is_dir()
            or (reserve_runtime and path.name.casefold().startswith("runtime.sqlite3"))):
        raise ContractError(f"snapshot destination must be a new {suffix} file in an existing directory")
    return path


def _copy(source, destination=None, *, limit=None, deadline=None):
    digest, size = sha256(), 0
    for block in iter(lambda: source.read(_BLOCK), b""):
        if deadline is not None and time.monotonic() >= deadline:
            raise ContractError("offline SQLite compaction reached its time limit")
        size += len(block)
        if limit is not None and size > limit:
            raise ContractError("snapshot exceeds the supported archive size")
        digest.update(block)
        if destination is not None:
            destination.write(block)
    return size, digest.hexdigest()


def _publish(staged, target, *, sqlite_target=False):
    # A hard link publishes a complete owned file atomically without replacing
    # a destination created by another command between validation and commit.
    if os.name != "nt":
        staged.chmod(0o600)
    with staged.open("r+b") as stream:
        os.fsync(stream.fileno())
    if sqlite_target:
        require_no_sqlite_companions(target)
    try:
        os.link(staged, target)
    except FileExistsError as exc:
        raise ContractError("snapshot destination already exists") from exc


def _snapshot_schema(db, size):
    version = db.execute("PRAGMA user_version").fetchone()[0]
    tables = {name for (name,) in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
    if not 1 <= version <= STORAGE_SCHEMA or not _CORE_COLUMNS.keys() <= tables:
        raise ContractError("snapshot is not a supported Agent Learning database")
    for name, required in _CORE_COLUMNS.items():
        columns = {row[1] for row in db.execute(f"PRAGMA table_info({name})")}
        if not required <= columns:
            raise ContractError("snapshot is not a supported Agent Learning database")
    page_size = db.execute("PRAGMA page_size").fetchone()[0]
    page_count = db.execute("PRAGMA page_count").fetchone()[0]
    if page_count * page_size != size:
        raise ContractError("snapshot file size does not match its SQLite page count")
    return version


def _snapshot_quick_check(db):
    if db.execute("PRAGMA quick_check(1)").fetchall() != [("ok",)]:
        raise ContractError("snapshot failed the SQLite integrity check")


def _legacy_catalog(db):
    tables, indexes = set(), []
    unexpected = "snapshot contains an unsupported SQLite schema object"
    for kind, name, table, page, sql in db.execute("SELECT type,name,tbl_name,rootpage,sql FROM sqlite_schema"):
        statement = " ".join(sql.split()) if sql else ""
        if kind == "table" and page == 0:
            fields = _LEGACY_VIRTUAL_TABLES.get(name)
            if not fields or table != name or statement != f"CREATE VIRTUAL TABLE {name} USING fts5({fields})":
                raise ContractError(unexpected)
        elif kind == "table" and page > 0 and statement.startswith("CREATE TABLE ") and table == name:
            tables.add(name)
        elif kind == "index" and page > 0 and (
                sql is None or statement.startswith(("CREATE INDEX ", "CREATE UNIQUE INDEX "))):
            indexes.append((name, table, statement))
        elif not (kind in {"trigger", "view"} and page == 0 and statement.startswith(f"CREATE {kind.upper()} ")):
            raise ContractError(unexpected)

    loaded_indexes = set()
    for table in tables:
        quoted = '"' + table.replace('"', '""') + '"'
        columns = db.execute(f"PRAGMA table_xinfo({quoted})").fetchall()
        if not columns or any(column[6] for column in columns):
            raise ContractError(unexpected)
        loaded_indexes.update((row[1], table) for row in db.execute(f"PRAGMA index_list({quoted})"))
    for name, table, statement in indexes:
        if (name, table) in loaded_indexes:
            continue
        known = _LEGACY_JSON_INDEXES.get(name)
        if known is None or (table, statement) != (known[0], f"CREATE INDEX {name} {known[1]}"):
            raise ContractError(unexpected)


def _quick_check_only(action, name, argument, database, source):
    allowed = (action == sqlite3.SQLITE_PRAGMA and name == "quick_check"
               and argument == "1" and database is None and source is None)
    return sqlite3.SQLITE_OK if allowed else sqlite3.SQLITE_DENY


def load_legacy_json_catalog(db, error):
    """Validate ignored JSON indexes on an existing read-only, untrusted connection."""
    if sqlite3.sqlite_version_info < (3, 38, 0) or not any(
            str(error) == f"malformed database schema ({name}) - unsafe use of {function}()"
            for name in _LEGACY_JSON_INDEXES for function in ("json_extract", "json_valid")):
        raise error
    if (db.execute("PRAGMA query_only").fetchone() != (1,) or
            db.execute("PRAGMA trusted_schema").fetchone() != (0,)):
        raise error
    # Both callers use mode=ro. Allow SQLite to skip unloadable definitions
    # only while enumerating the catalog, checking every omitted index.
    db.execute("PRAGMA writable_schema=ON")
    try:
        _legacy_catalog(db)
    finally:
        db.execute("PRAGMA writable_schema=OFF")


def _sqlite_snapshot(path, *, deadline=None):
    with path.open("rb") as stream:
        if stream.read(len(_SQLITE_HEADER)) != _SQLITE_HEADER:
            raise ContractError("snapshot does not contain a SQLite database")
    uri = path.as_uri() + "?mode=ro&immutable=1"
    size = path.stat().st_size
    try:
        with closing(sqlite3.connect(uri, uri=True, timeout=1)) as db:
            if deadline is not None:
                db.set_progress_handler(lambda: int(time.monotonic() >= deadline), 10_000)
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            try:
                version = _snapshot_schema(db, size)
            except sqlite3.DatabaseError as exc:
                load_legacy_json_catalog(db, exc)
                version = _snapshot_schema(db, size)
                # Reload the audited definitions on the same open file solely
                # for the physical check. No application SQL is authorized.
                db.execute("PRAGMA writable_schema=RESET")
                db.execute("PRAGMA trusted_schema=ON")
                db.set_authorizer(_quick_check_only)
            _snapshot_quick_check(db)
            return version
    except sqlite3.DatabaseError as exc:
        if deadline is not None and time.monotonic() >= deadline:
            raise ContractError("offline SQLite compaction reached its time limit") from exc
        raise ContractError("snapshot failed the SQLite integrity check") from exc


def backup_compressed(home, destination, *, host="codex", host_instance="default"):
    """Capture the whole shared database without opening a writable Runtime."""
    target = _target(destination, ".xz" if Path(destination).suffix.lower() == ".xz" else ".gz")
    codec = compression_for(target)
    with TemporaryDirectory(prefix=".alp-snapshot-", dir=target.parent) as temporary:
        raw = Path(temporary) / "snapshot.sqlite3"
        staged = Path(temporary) / "snapshot.compressed"
        deadline = time.monotonic() + _BACKUP_SECONDS

        def check_deadline(_status, _remaining, _total):
            if time.monotonic() >= deadline:
                raise ContractError("shared SQLite backup reached its time limit")

        with open_workspace_link_view(home, host=host, host_instance=host_instance) as view, \
                closing(sqlite3.connect(raw)) as backup:
            # Materialize the WAL read snapshot before the first paged copy.
            # Between backup steps writers can commit without restarting this copy.
            view.db.execute("BEGIN")
            view.db.execute("SELECT name FROM sqlite_schema LIMIT 1").fetchone()
            view.db.backup(backup, pages=256, progress=check_deadline, sleep=0.1)
        schema = _sqlite_snapshot(raw)
        with raw.open("rb") as source, staged.open("xb") as output:
            with compression_writer(output, codec) as archive:
                size, digest = _copy(source, archive, limit=_MAX_RESTORED_BYTES)
        with compression_reader(staged) as archive:
            if _copy(archive, limit=size) != (size, digest):
                raise ContractError("compressed snapshot verification failed")
        archive_bytes = staged.stat().st_size
        _publish(staged, target)
    return {"status": "backed_up", "scope": "shared_database", "format": "sqlite3+" + codec, "path": str(target),
            "schema_version": schema, "database_bytes": size, "archive_bytes": archive_bytes, "sha256": digest}


def unpack_compressed_backup(source, destination, *, expected_sha256=None):
    """Recover the exact SQLite snapshot to a new offline file."""
    if expected_sha256 is not None:
        if (not isinstance(expected_sha256, str) or len(expected_sha256) != 64
                or any(char not in hexdigits for char in expected_sha256)):
            raise ContractError("expected snapshot SHA-256 must contain 64 hexadecimal digits")
        expected_sha256 = expected_sha256.lower()
    archive = Path(source).expanduser().resolve(strict=True)
    target = _target(destination, ".sqlite3", reserve_runtime=True)
    require_no_sqlite_companions(target)
    with TemporaryDirectory(prefix=".alp-snapshot-", dir=target.parent) as temporary:
        staged = Path(temporary) / "snapshot.sqlite3"
        try:
            with compression_reader(archive) as contents, staged.open("xb") as output:
                size, digest = _copy(contents, output, limit=_MAX_RESTORED_BYTES)
        except (gzip.BadGzipFile, EOFError, zlib.error) as exc:
            raise ContractError("compressed snapshot is invalid or incomplete") from exc
        if expected_sha256 is not None and digest != expected_sha256:
            raise ContractError("snapshot SHA-256 does not match")
        schema = _sqlite_snapshot(staged)
        _publish(staged, target, sqlite_target=True)
    return {"status": "restored", "scope": "offline_shared_snapshot", "path": str(target),
            "schema_version": schema, "database_bytes": size, "sha256": digest}
