"""Repack an offline snapshot while preserving the replay and attribution keys."""
from contextlib import closing
from pathlib import Path
import sqlite3
from string import hexdigits
from tempfile import TemporaryDirectory
import time

from .runtime import ContractError
from .storage_paths import require_no_sqlite_companions
from .storage_snapshot import _copy, _MAX_RESTORED_BYTES, _publish, _sqlite_snapshot, _target


_MIN_SQLITE = (3, 45, 0)


def _name(identifier):
    return '"' + identifier.replace('"', '""') + '"'


def _connect(path, deadline):
    db = sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True, timeout=1)
    db.set_progress_handler(lambda: int(time.monotonic() >= deadline), 10_000)
    db.execute("PRAGMA trusted_schema=OFF")
    return db


def _schema(db):
    return (db.execute("PRAGMA user_version").fetchone(),
            db.execute("PRAGMA application_id").fetchone(),
            db.execute("SELECT type,name,tbl_name,sql FROM sqlite_schema ORDER BY type,name").fetchall())


def _rows(db, table, without_rowid):
    name = _name(table)
    columns = db.execute(f"PRAGMA main.table_xinfo({name})").fetchall()
    if without_rowid:
        primary = sorted((column[5], column[1]) for column in columns if column[5])
        keys = ",".join(_name(column) for _, column in primary)
        return db.execute(f"SELECT * FROM main.{name} ORDER BY {keys}")
    declared_names = {column[1].casefold() for column in columns}
    for identifier in ("_rowid_", "rowid", "oid"):
        if identifier not in declared_names:
            return db.execute(f"SELECT {identifier},* FROM main.{name} ORDER BY {identifier}")
    raise ContractError("snapshot contains a table without an accessible row identity")


def _verify_copy(original, compacted, deadline):
    with closing(_connect(original, deadline)) as before, closing(_connect(compacted, deadline)) as after:
        if after.execute("PRAGMA integrity_check(1)").fetchall() != [("ok",)]:
            raise ContractError("compacted snapshot failed the SQLite integrity check")
        if _schema(before) != _schema(after):
            raise ContractError("compaction changed the stored schema or application metadata")
        tables, rows = 0, 0
        for _, table, kind, _, without_rowid, _ in before.execute("PRAGMA main.table_list"):
            if kind not in {"table", "shadow", "virtual"} or table == "sqlite_schema":
                continue
            old, new = _rows(before, table, without_rowid), _rows(after, table, without_rowid)
            while True:
                if time.monotonic() >= deadline:
                    raise ContractError("offline SQLite compaction reached its time limit")
                left, right = old.fetchone(), new.fetchone()
                if left != right or (left is not None and any(type(a) is not type(b) for a, b in zip(left, right))):
                    raise ContractError(f"compaction changed records or row identities in {table}")
                if left is None:
                    break
                rows += 1
            tables += 1
    return {"tables": tables, "rows": rows}


def _file_identity(path, deadline=None):
    require_no_sqlite_companions(path)
    with path.open("rb") as stream:
        return _copy(stream, limit=_MAX_RESTORED_BYTES, deadline=deadline)


def compact_snapshot_copy(source, destination, *, expected_sha256):
    """Publish a smaller, independently verified file without replacing the source."""
    if sqlite3.sqlite_version_info < _MIN_SQLITE:
        raise ContractError("offline compaction requires SQLite 3.45 or newer; backup and restore are still available")
    if (not isinstance(expected_sha256, str) or len(expected_sha256) != 64
            or any(char not in hexdigits for char in expected_sha256)):
        raise ContractError("expected snapshot SHA-256 must contain 64 hexadecimal digits")
    original = Path(source).expanduser().resolve(strict=True)
    if (not original.is_file() or original.suffix.lower() != ".sqlite3"
            or original.name.casefold().startswith("runtime.sqlite3")):
        raise ContractError("compaction source must be a restored offline .sqlite3 snapshot")
    target = _target(destination, ".sqlite3", reserve_runtime=True)
    require_no_sqlite_companions(target)
    deadline = time.monotonic() + 300
    database_bytes, digest = _file_identity(original, deadline)
    if digest != expected_sha256.lower():
        raise ContractError("snapshot SHA-256 does not match")
    schema = _sqlite_snapshot(original, deadline=deadline)
    with TemporaryDirectory(prefix=".alp-compact-", dir=target.parent) as temporary:
        staged = Path(temporary) / "compacted.sqlite3"
        try:
            with closing(_connect(original, deadline)) as db:
                db.execute("VACUUM INTO ?", (str(staged),))
            compacted_bytes = staged.stat().st_size
            receipt = {"scope": "offline_shared_snapshot", "schema_version": schema, "database_bytes": database_bytes,
                       "compacted_bytes": compacted_bytes, "saved_bytes": max(0, database_bytes - compacted_bytes)}
            saved_space = compacted_bytes < database_bytes
            if saved_space:
                verified = _verify_copy(original, staged, deadline)
            if _file_identity(original, deadline) != (database_bytes, digest):
                raise ContractError("source changed during offline SQLite compaction")
            if not saved_space:
                return {**receipt, "status": "no_savings", "verified": None}
            with staged.open("rb") as stream:
                _, compacted_digest = _copy(stream, limit=_MAX_RESTORED_BYTES, deadline=deadline)
            _publish(staged, target, sqlite_target=True)
        except sqlite3.DatabaseError as exc:
            if time.monotonic() >= deadline:
                raise ContractError("offline SQLite compaction reached its time limit") from exc
            if "unsafe use of json_" in str(exc).lower():
                raise ContractError("offline compaction requires SQLite with trusted-schema support for JSON indexes") from exc
            raise ContractError("offline SQLite compaction could not verify the copy") from exc
    return {**receipt, "status": "compacted", "path": str(target),
            "sha256": compacted_digest, "verified": verified}
