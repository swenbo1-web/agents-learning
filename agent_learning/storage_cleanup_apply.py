"""Reversible maintenance for derived file-filter observations only."""
from __future__ import annotations

from contextlib import closing, contextmanager
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import time
import zlib

from .host_sessions import host_scope_key
from .runtime import ContractError
from .runtime_storage import STORAGE_SCHEMA
from .storage_cleanup_preview import _BATCH_LIMIT, cleanup_batch, cleanup_plan_id, encode_cleanup
from .storage_compression import compression_for, compression_reader, compression_writer
from .workspace_links import open_workspace_link_view, workspace_project


_ARCHIVE_LIMIT = 4 * 1024 * 1024
_ARCHIVE_FORMAT = "agent-learning-file-diagnostics-v1"
_KEY = "project=? AND host=? AND conversation=? AND event_id=?"
_TABLE = "work_file_observations"
_BATCHES = "storage_file_diagnostic_batches"
_RETIRED = "storage_retired_file_diagnostics"


def _request(workspace, confirm, host, host_instance):
    if confirm is not True:
        raise ContractError("file diagnostic maintenance requires --confirm")
    if not workspace or not Path(workspace).is_absolute() or not Path(workspace).is_dir():
        raise ContractError("storage maintenance requires an explicit absolute --workspace directory")
    host_scope_key(host, host_instance)


def _cutoff_valid(cutoff):
    return type(cutoff) in (int, float) and math.isfinite(cutoff) and 0 < cutoff


def _plan_valid(plan_id):
    return isinstance(plan_id, str) and re.fullmatch(r"[0-9a-f]{64}", plan_id)


def _db_path(view):
    return (view.home / "runtime.sqlite3").resolve(strict=True)


def _archive_path(archive, database):
    supplied = Path(archive).expanduser()
    if not supplied.is_absolute() or supplied.is_symlink():
        raise ContractError("diagnostic archive must be an absolute path to a regular file")
    path = supplied.resolve()
    if path in {database, *(Path(str(database) + suffix) for suffix in ("-wal", "-shm", "-journal"))}:
        raise ContractError("diagnostic archive cannot target a runtime database file")
    return path


def _budget(db):
    deadline = time.monotonic() + 8
    db.set_progress_handler(lambda: time.monotonic() >= deadline, 2000)


def _schema(db):
    if db.execute("PRAGMA user_version").fetchone()[0] not in {25, STORAGE_SCHEMA}:
        raise ContractError("diagnostic maintenance requires database schema 25 or newer supported schema")


@contextmanager
def _write_project(home, workspace, host, host_instance):
    with open_workspace_link_view(home, host=host, host_instance=host_instance) as view:
        database = _db_path(view)
        with closing(sqlite3.connect(database.as_uri() + "?mode=rw", uri=True,
                                     timeout=1, isolation_level=None)) as db:
            db.row_factory = sqlite3.Row
            view.db = db
            _budget(db)
            db.execute("BEGIN IMMEDIATE")
            try:
                _schema(db)
                project = workspace_project(view, workspace)
                yield db, project
                db.execute("COMMIT")
            except BaseException:
                if db.in_transaction:
                    db.set_progress_handler(None, 0)
                    db.execute("ROLLBACK")
                raise


def _install_ledger(db):
    db.execute(f"CREATE TABLE IF NOT EXISTS {_BATCHES}(project TEXT NOT NULL,plan_id TEXT NOT NULL,"
               "archive_digest TEXT NOT NULL,state TEXT NOT NULL CHECK(state IN ('cleaned','restored')),"
               "PRIMARY KEY(project,plan_id)) WITHOUT ROWID")
    db.execute(f"CREATE TABLE IF NOT EXISTS {_RETIRED}(project TEXT NOT NULL,host TEXT NOT NULL,"
               "conversation TEXT NOT NULL,event_id TEXT NOT NULL,plan_id TEXT NOT NULL,"
               "PRIMARY KEY(project,host,conversation,event_id)) WITHOUT ROWID")
    # The insert fence applies to older hosts still sharing this database.
    # Install it only for explicitly archived keys, never for an entire age range.
    db.execute(f"CREATE TRIGGER IF NOT EXISTS storage_preserve_file_diagnostic_replay "
               f"BEFORE INSERT ON {_TABLE} WHEN EXISTS (SELECT 1 FROM {_RETIRED} "
               "WHERE project=NEW.project AND host=NEW.host AND conversation=NEW.conversation "
               "AND event_id=NEW.event_id) BEGIN SELECT RAISE(IGNORE); END")


def _receipt(db, project, plan_id):
    if not db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name=?", (_BATCHES,)).fetchone():
        return None
    return db.execute(f"SELECT archive_digest,state FROM {_BATCHES} WHERE project=? AND plan_id=?",
                      (project, plan_id)).fetchone()


def _decode_archive(raw):
    if len(raw) > _ARCHIVE_LIMIT:
        raise ContractError("diagnostic archive exceeds size limit")
    bundle = json.loads(raw)
    if (not isinstance(bundle, dict) or set(bundle) != {"format", "project", "cutoff", "plan_id", "rows"}
            or bundle["format"] != _ARCHIVE_FORMAT or not isinstance(bundle["project"], str)
            or not bundle["project"] or not _cutoff_valid(bundle["cutoff"]) or not _plan_valid(bundle["plan_id"])
            or not isinstance(bundle["rows"], list) or not 1 <= len(bundle["rows"]) <= _BATCH_LIMIT):
        raise ContractError("invalid diagnostic archive")
    keys = set()
    for row in bundle["rows"]:
        if (not isinstance(row, list) or len(row) != 9 or row[0] != bundle["project"]
                or not all(isinstance(value, str) and value for value in row[:4])
                or type(row[4]) not in (float, int) or not math.isfinite(row[4]) or row[4] >= bundle["cutoff"]
                or not all(type(value) is int and value >= 0 for value in row[5:8])
                or not isinstance(row[8], str) or tuple(row[:4]) in keys):
            raise ContractError("invalid diagnostic archive row")
        keys.add(tuple(row[:4]))
    if (cleanup_plan_id(bundle["project"], bundle["cutoff"], bundle["rows"]) != bundle["plan_id"]
            or encode_cleanup(bundle) != raw):
        raise ContractError("diagnostic archive content does not match its plan")
    return bundle


def _read_archive(path):
    if not path.is_file() or path.stat().st_size > _ARCHIVE_LIMIT + 65536:
        raise ContractError("diagnostic archive must be an existing bounded file")
    try:
        with compression_reader(path) as stream:
            raw = stream.read(_ARCHIVE_LIMIT + 1)
        return _decode_archive(raw), sha256(raw).hexdigest()
    except (EOFError, OSError, ValueError, RecursionError, zlib.error) as exc:
        if isinstance(exc, ContractError):
            raise
        raise ContractError("diagnostic archive could not be verified") from exc


def _archive_body(project, cutoff, plan_id, rows):
    return encode_cleanup({"format": _ARCHIVE_FORMAT, "project": project, "cutoff": cutoff,
                           "plan_id": plan_id, "rows": rows})


def _publish_archive(path, project, cutoff, plan_id, rows):
    raw = _archive_body(project, cutoff, plan_id, rows)
    _decode_archive(raw)  # Verify that the current batch really can be restored.
    if not path.parent.is_dir():
        raise ContractError("diagnostic archive requires an existing directory")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".diagnostics-", delete=False) as stream:
            temporary = Path(stream.name)
            with compression_writer(stream, compression_for(path), gzip_level=9) as archive:
                archive.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        _, verified = _read_archive(temporary)
        if verified != sha256(raw).hexdigest():
            raise ContractError("written diagnostic archive failed its checksum")
        # A hard link publishes the flushed file atomically and never overwrites.
        os.link(temporary, path)
        return verified
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _result(status, project, plan_id, rows, path):
    return {"status": status, "project_id": project, "plan_id": plan_id, "rows": rows,
            "archive": str(path) if path is not None else None, "filesystem_reclaim_bytes": None}


def _file_identity(path):
    if path.is_symlink():
        raise ContractError("diagnostic archive path changed")
    info = path.stat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def cleanup_diagnostics(home, workspace, archive, *, retain_days, cutoff, expected_plan_id,
                        confirm, host="codex", host_instance="default"):
    """Archive an exact preview, recheck it against live project state, then retire it."""
    _request(workspace, confirm, host, host_instance)
    if type(retain_days) is not int or not 1 <= retain_days <= 3650:
        raise ContractError("--retain-days must be an integer in 1..3650")
    if not _cutoff_valid(cutoff) or cutoff > time.time() - retain_days * 86400:
        raise ContractError("--cutoff must match a preview older than the retention window")
    cutoff = float(cutoff)
    if not _plan_valid(expected_plan_id):
        raise ContractError("--plan-id must be copied from the cleanup preview")
    with open_workspace_link_view(home, host=host, host_instance=host_instance) as view:
        db = view.db
        _budget(db)
        db.execute("BEGIN")
        _schema(db)
        project = workspace_project(view, workspace)
        path = _archive_path(archive, _db_path(view))
        receipt = _receipt(db, project, expected_plan_id)
        if receipt is not None:
            bundle, checksum = _read_archive(path)
            if bundle["project"] != project or bundle["plan_id"] != expected_plan_id or checksum != receipt[0]:
                raise ContractError("diagnostic archive does not match the cleanup receipt")
            return _result("already_" + receipt[1], project, expected_plan_id, len(bundle["rows"]), path)
        rows = cleanup_batch(db, project, cutoff)
        if cleanup_plan_id(project, cutoff, rows) != expected_plan_id:
            raise ContractError("cleanup preview changed; obtain a new plan")
    if not rows:
        return _result("nothing_to_clean", project, expected_plan_id, 0, None)

    # A concurrent publisher or failed commit can leave an exact archive to reuse.
    expected_checksum = None
    if not path.exists():
        try:
            expected_checksum = _publish_archive(path, project, cutoff, expected_plan_id, rows)
        except FileExistsError:
            pass  # Another publisher won creation. Verify its file below.
    if expected_checksum is None:
        expected_checksum = sha256(_archive_body(project, cutoff, expected_plan_id, rows)).hexdigest()
    identity = _file_identity(path)
    try:
        _, checksum = _read_archive(path)
    except ContractError as exc:
        raise ContractError("existing diagnostic archive does not match the cleanup batch") from exc
    if checksum != expected_checksum or _file_identity(path) != identity:
        raise ContractError("existing diagnostic archive does not match the cleanup batch")
    if hasattr(os, "O_DIRECTORY"):
        # Each caller can commit once the verified archive's directory entry is durable.
        descriptor = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    with _write_project(home, workspace, host, host_instance) as (db, current_project):
        if current_project != project or _file_identity(path) != identity:
            raise ContractError("cleanup preview changed; archive retained and no rows retired")
        receipt = _receipt(db, project, expected_plan_id)
        if receipt is not None:
            if receipt[0] != checksum:
                raise ContractError("diagnostic archive does not match the cleanup receipt")
            return _result("already_" + receipt[1], project, expected_plan_id, len(rows), path)
        # A full batch is ordered by created first. Later timestamps cannot
        # change its membership, but new rows tied at its end still can.
        # Restrict the indexed scan, never the per-owner retention boundary.
        # Short batches must still detect new eligible rows up to the cutoff.
        recheck_cutoff = cutoff
        if len(rows) == _BATCH_LIMIT:
            recheck_cutoff = min(cutoff, math.nextafter(rows[-1][4], math.inf))
        if cleanup_batch(db, project, recheck_cutoff) != rows:
            raise ContractError("cleanup preview changed; archive retained and no rows retired")
        _install_ledger(db)
        db.execute(f"INSERT INTO {_BATCHES} VALUES(?,?,?,'cleaned')", (project, expected_plan_id, checksum))
        db.executemany(f"INSERT INTO {_RETIRED} VALUES(?,?,?,?,?)", ((*row[:4], expected_plan_id) for row in rows))
        if db.executemany(f"DELETE FROM {_TABLE} WHERE {_KEY}", (row[:4] for row in rows)).rowcount != len(rows):
            raise ContractError("cleanup did not retire its exact batch")
    return _result("cleaned", project, expected_plan_id, len(rows), path)


def restore_diagnostics(home, workspace, archive, *, confirm, host="codex", host_instance="default"):
    """Restore a verified archive to exactly its original registered project."""
    _request(workspace, confirm, host, host_instance)
    with open_workspace_link_view(home, host=host, host_instance=host_instance) as view:
        path = _archive_path(archive, _db_path(view))
        _schema(view.db)
        expected_project = workspace_project(view, workspace)
    bundle, checksum = _read_archive(path)
    project, plan_id, rows = bundle["project"], bundle["plan_id"], bundle["rows"]
    if expected_project != project:
        raise ContractError("diagnostic archive belongs to another project")
    with _write_project(home, workspace, host, host_instance) as (db, current_project):
        if current_project != project:
            raise ContractError("diagnostic archive belongs to another project")
        receipt = _receipt(db, project, plan_id)
        if receipt is None or receipt[0] != checksum:
            raise ContractError("diagnostic archive has no matching local cleanup receipt")
        if receipt[1] == "restored":
            return _result("already_restored", project, plan_id, len(rows), path)
        for row in rows:
            key = row[:4]
            retired = db.execute(f"SELECT plan_id FROM {_RETIRED} WHERE {_KEY}", key).fetchone()
            previous = db.execute(f"SELECT * FROM {_TABLE} WHERE {_KEY}", key).fetchone()
            if retired is None or retired[0] != plan_id or (previous is not None and tuple(previous) != tuple(row)):
                raise ContractError("diagnostic restore conflicts with local data")
            db.execute(f"DELETE FROM {_RETIRED} WHERE {_KEY}", key)
            if previous is None and db.execute(f"INSERT INTO {_TABLE} VALUES(?,?,?,?,?,?,?,?,?)", row).rowcount != 1:
                raise ContractError("diagnostic row could not be restored")
        db.execute(f"UPDATE {_BATCHES} SET state='restored' WHERE project=? AND plan_id=?", (project, plan_id))
    return _result("restored", project, plan_id, len(rows), path)
