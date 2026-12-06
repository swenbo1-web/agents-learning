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


def _target(destination, suffix, *, reserve_runtime=False):
    path = Path(destination).expanduser().absolute()
    if (path.suffix.lower() != suffix or os.path.lexists(path) or not path.parent.is_dir()
            or (reserve_runtime and path.name.casefold().startswith("runtime.sqlite3"))):
        raise ContractError(f"snapshot destination must be a new {suffix} file in an existing directory")
    return path


def _copy(source, destination=None, *, limit=None):
    digest, size = sha256(), 0
    for block in iter(lambda: source.read(_BLOCK), b""):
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


def _sqlite_snapshot(path):
    with path.open("rb") as stream:
        if stream.read(len(_SQLITE_HEADER)) != _SQLITE_HEADER:
            raise ContractError("snapshot does not contain a SQLite database")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True, timeout=1)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        tables = {name for (name,) in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
        if not 1 <= version <= STORAGE_SCHEMA or not _CORE_COLUMNS.keys() <= tables:
            raise ContractError("snapshot is not a supported Agent Learning database")
        for name, required in _CORE_COLUMNS.items():
            columns = {row[1] for row in db.execute(f"PRAGMA table_info({name})")}
            if not required <= columns:
                raise ContractError("snapshot is not a supported Agent Learning database")
        if db.execute("PRAGMA quick_check(1)").fetchall() != [("ok",)]:
            raise ContractError("snapshot failed the SQLite integrity check")
        return version


def backup_compressed(home, destination, *, host="codex", host_instance="default"):
    """Capture the whole shared database without opening a writable Runtime."""
    target = _target(destination, ".gz")
    with TemporaryDirectory(prefix=".alp-snapshot-", dir=target.parent) as temporary:
        raw = Path(temporary) / "snapshot.sqlite3"
        staged = Path(temporary) / "snapshot.sqlite3.gz"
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
            with gzip.GzipFile(filename="", mode="wb", fileobj=output, mtime=0, compresslevel=4) as archive:
                size, digest = _copy(source, archive, limit=_MAX_RESTORED_BYTES)
        with gzip.open(staged, "rb") as archive:
            if _copy(archive, limit=size) != (size, digest):
                raise ContractError("compressed snapshot verification failed")
        archive_bytes = staged.stat().st_size
        _publish(staged, target)
    return {"status": "backed_up", "scope": "shared_database", "format": "sqlite3+gzip", "path": str(target),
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
            with gzip.open(archive, "rb") as contents, staged.open("xb") as output:
                size, digest = _copy(contents, output, limit=_MAX_RESTORED_BYTES)
        except (gzip.BadGzipFile, EOFError, zlib.error) as exc:
            raise ContractError("compressed snapshot is invalid or incomplete") from exc
        if expected_sha256 is not None and digest != expected_sha256:
            raise ContractError("snapshot SHA-256 does not match")
        schema = _sqlite_snapshot(staged)
        _publish(staged, target, sqlite_target=True)
    return {"status": "restored", "scope": "offline_shared_snapshot", "path": str(target),
            "schema_version": schema, "database_bytes": size, "sha256": digest}
