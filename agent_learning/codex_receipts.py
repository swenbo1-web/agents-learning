"""Codex observe-mode receipts when the main WAL writer could not be acquired.

The small journal is independent of the busy database. It contains no tool
arguments, response bodies, handles or commands. A receipt never grants permission
or establishes success. A verified root interrupt can only pause its original task.
"""
from __future__ import annotations

from collections import Counter
from contextlib import closing, contextmanager
import json
import re
import sqlite3
import stat
import time

from .sqlite_policy import is_busy_error


JOURNAL = "hook-receipts.sqlite3"
LIMIT = 512
BATCH = 8
TTL = 86400
SLOW_MS = 100
WRITER_METRICS = ("writer_slow", "writer_wait_ms", "writer_long", "writer_held_ms")
_APP_ID = 0x414C5231  # ALR1, independent of the main database schema.
_HASH = re.compile(r"[0-9a-f]{64}")
_NAME = re.compile(r"[a-zA-Z0-9_.:-]{1,120}")
_TOOLS = {"PreToolUse", "PostToolUse"}
_INTERRUPT = "root-interrupt-v1"  # distinct from any operation digest
_TASK_UPDATE = "mcp__agent_learning__task_update"
_ERRORS = (sqlite3.Error, OSError, ValueError, TypeError, OverflowError, RecursionError)


def switch_pre_event(runtime, previous, input_digest):
    """Bind a committed MCP task replacement to one exact native request, never by time."""
    rows = runtime.db.execute(
        "SELECT e.id,e.tool_input_digest FROM operations o JOIN events e ON e.id=o.last_event "
        "WHERE o.project=? AND o.conversation=? AND o.task_id=? AND o.task_revision=? AND o.state='started' "
        "AND o.task_write_version=? AND o.execution_epoch=? AND o.host_epoch=? AND o.tool_name=? "
        "AND o.agent IS NULL AND o.assignment_id IS NULL AND o.conflict=0 AND o.observation='unknown' "
        "AND o.decision IN ('allowed','observed') AND e.project=o.project AND e.conversation=o.conversation "
        "AND e.operation=o.id AND e.type='PreToolUse' AND e.outcome='unknown' AND e.agent IS NULL "
        "AND e.assignment_id IS NULL AND e.task_id=o.task_id AND e.task_revision=o.task_revision "
        "AND e.task_write_version=o.task_write_version AND e.execution_epoch=o.execution_epoch LIMIT 2",
        (previous["project"], previous["conversation"], previous["id"], previous["revision"],
         previous["write_version"], previous["execution_epoch"], runtime.session_epoch(), _TASK_UPDATE)
    ).fetchall()
    if len(rows) == 1 and rows[0]["tool_input_digest"] == input_digest:
        return rows[0]["id"]
    return None


def reconcile_task_switch(db, event, turn, epoch):
    """A later root call proves progress, not the missing Post's outcome."""
    if not isinstance(turn, str) or not turn.strip() or len(turn) > 250 or not event["task_write_version"]:
        return
    # A replacement can append two phase markers. Never search older turns
    # for a plausible match or sweep unrelated, parallel or background work.
    rows = db.execute(
        "SELECT rowid,id,type FROM events INDEXED BY events_scope WHERE project=? AND conversation=? "
        "ORDER BY created DESC,rowid DESC LIMIT 5", (event["project"], event["conversation"])).fetchall()
    if not rows or rows[0]["id"] != event["id"]:
        return
    offset = 1
    for marker in ("PhaseRequestContext", "PhaseWindowStarted"):
        if offset < len(rows) and rows[offset]["type"] == marker:
            offset += 1
    if len(rows) < offset + 2 or rows[offset]["type"] != "TaskUpdate" or rows[offset+1]["type"] != "PreToolUse":
        return
    update, pre = rows[offset:offset+2]
    if any(new["rowid"] <= old["rowid"] for new, old in zip(rows[:offset+1], rows[1:])):
        return
    db.execute(
        "UPDATE operations SET state='unknown' WHERE project=? AND conversation=? AND host_epoch=? "
        "AND id=(SELECT operation FROM events WHERE id=? AND type='PreToolUse' AND outcome='unknown' "
        "AND json_valid(payload) AND json_extract(payload,'$.turn_id')=? AND json_extract(payload,'$.host_epoch')=? "
        "AND json_extract(payload,'$.tool_name')=?) AND last_event=? AND tool_name=? "
        "AND agent IS NULL AND assignment_id IS NULL AND state='started' AND observation='unknown' "
        "AND conflict=0 AND decision IN ('allowed','observed') AND task_id<>? AND task_write_version=? "
        "AND EXISTS(SELECT 1 FROM events WHERE id=? AND type='TaskUpdate' AND outcome='unknown' "
        "AND task_id=? AND task_write_version=? AND json_valid(payload) AND json_extract(payload,'$.switch_pre_event')=?)",
        (event["project"], event["conversation"], epoch, pre["id"], turn, epoch, _TASK_UPDATE,
         pre["id"], _TASK_UPDATE, event["task_id"], event["task_write_version"] - 1,
         update["id"], event["task_id"], event["task_write_version"], pre["id"]))


class ReceiptStaged(Exception):
    """Only raised after an independent durable commit, never from inside a live event."""


@contextmanager
def _open(path, *, create=False, read=False, nowait=False):
    try:
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise OSError("invalid receipt journal path")
    except FileNotFoundError:
        if not create:
            raise
    mode = "rwc" if create else "ro" if read else "rw"
    # Independent database. Never wait for this while holding the primary writer.
    timeout = 0 if nowait else .5 if create else .05
    with closing(sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True,
                                 timeout=timeout, isolation_level=None)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        if read:
            db.execute("PRAGMA query_only=ON")
        if create:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
        app = db.execute("PRAGMA application_id").fetchone()[0]
        if create and app == 0 and not db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
            db.execute(f"PRAGMA application_id={_APP_ID}")
        elif app != _APP_ID:
            raise ValueError("unrecognized receipt journal")
        yield db


def journal_counts(home):
    """Read only hashed project buckets. An unreadable journal is not an empty journal."""
    path = home / JOURNAL
    try:
        if not path.exists():
            return Counter()
        with _open(path, read=True) as db:
            return Counter(row[0] for row in db.execute("SELECT substr(owner,1,64) FROM pending LIMIT ?",
                                                        (LIMIT,)))
    except _ERRORS:
        return None


def _stage(path, owner, body):
    from .runtime import digest, encode

    key = digest([owner, body])
    with _open(path, create=True, nowait=body[1] == _INTERRUPT) as db:
        db.execute("CREATE TABLE IF NOT EXISTS pending(id TEXT PRIMARY KEY,owner TEXT NOT NULL,"
                   "operation TEXT NOT NULL,created REAL NOT NULL,body TEXT NOT NULL)")
        now = time.time()
        db.execute("DELETE FROM pending WHERE created<?", (now - TTL,))
        if not db.execute("SELECT 1 FROM pending WHERE id=?", (key,)).fetchone():
            if db.execute("SELECT count(*) FROM pending").fetchone()[0] >= LIMIT:
                return False
            db.execute("INSERT INTO pending VALUES(?,?,?,?,?)", (key, owner, body[1], now, encode(body)))
        db.execute("COMMIT")
    return True


def _pending(path, owner, operation, kind):
    if not path.is_file():
        return []
    with _open(path, read=True) as db:
        # Check the root interruption before any old tool receipts.
        # A live Pre takes precedence. Do not process its queued Post first.
        return db.execute("SELECT id,created,body FROM pending WHERE owner=? "
                          "AND operation IS NOT ? ORDER BY operation=? DESC,operation IS ? DESC,rowid LIMIT ?",
                          (owner, operation if kind == "PreToolUse" else None, _INTERRUPT, operation, BATCH)).fetchall()


def _ack(path, keys):
    if keys:
        with _open(path) as db:
            db.execute("BEGIN IMMEDIATE")
            db.executemany("DELETE FROM pending WHERE id=?", [(k,) for k in keys])
            db.execute("COMMIT")


def _boundary(runtime, project, conversation, agent, binding):
    """Take one consistent snapshot. Never guess a task after a writer delay."""
    from .admin_routing import _read_snapshot
    from .runtime import digest

    with _read_snapshot(runtime):
        if not runtime.db.execute("SELECT 1 FROM session_projects WHERE project=? AND conversation=?",
                                  (project, conversation)).fetchone():
            return None, None
        epoch = runtime.session_epoch()
        turn = runtime.db.execute("SELECT prompt_event,closed FROM phase_root_turns "
                                  "WHERE project=? AND host_scope=? AND conversation=?",
                                  (project, runtime._session_scope(), conversation)).fetchone()
        if agent:
            source = runtime.hook_binding(project, conversation, agent)
            if not source:
                return None, None
            task = tuple(source[k] for k in ("id", "revision", "write_version", "execution_epoch", "assignment_id"))
        else:
            # No need to parse the potentially large task scope on every callback.
            row = runtime.db.execute("SELECT id,revision,write_version,execution_epoch FROM tasks "
                                     "WHERE project=? AND conversation=?", (project, conversation)).fetchone()
            task = (*row, None) if row else (None,) * 5
        store = (runtime.home / "runtime.sqlite3").stat()
        guard = digest([store.st_dev, store.st_ino, binding["receipt_digest"], binding.get("checkout"),
                        binding.get("worktree_registration"),
                        epoch, runtime.host_epoch(), task, tuple(turn) if turn else None])
        return guard, task


def root_interrupt_key(runtime, conversation, epoch, turn):
    """A recovered interrupt and its late native replay must fence at most once."""
    if runtime.host == "codex" and isinstance(turn, str) and turn.strip() and len(turn) <= 250:
        return [_INTERRUPT, runtime._session_scope(), epoch, conversation, turn]
    return None


def _interrupt_anchor(runtime, project, conversation, task, turn=None):
    """Require the last native observation to identify this active parent turn.

    The last event ID also fences progress when phase tracking is disabled.
    Only digests leave the main database.
    """
    from .phase_turns import allows_deferred_interrupt
    from .runtime import digest

    if not task or not task[0]:
        return None
    row = runtime.db.execute(
        "SELECT e.id,e.type,e.payload FROM events e INDEXED BY events_scope "
        "WHERE e.project=? AND e.conversation=? ORDER BY e.created DESC,e.rowid DESC LIMIT 1",
        (project, conversation)).fetchone()
    if not row or row["type"] not in _TOOLS | {"UserPromptSubmit"}:
        return None
    payload = json.loads(row["payload"])
    if not isinstance(payload, dict):
        return None
    seen = payload.get("turn_id")
    epoch = runtime.session_epoch()
    key = root_interrupt_key(runtime, conversation, epoch, seen)
    if (not key or (turn is not None and seen != turn) or payload.get("host_epoch") != epoch
            or payload.get("truncated") or payload.get("receipt_only")
            or not allows_deferred_interrupt(runtime, project, conversation, seen)):
        return None
    if not runtime.db.execute(
            "SELECT 1 FROM events e JOIN tasks t ON t.project=e.project AND t.conversation=e.conversation "
            "WHERE e.id=? AND e.agent IS NULL AND e.assignment_id IS NULL AND e.outcome!='invalidated' "
            "AND t.status='active' AND e.task_id=t.id AND e.task_revision=t.revision "
            "AND e.task_write_version=t.write_version AND e.execution_epoch=t.execution_epoch "
            "AND NOT EXISTS(SELECT 1 FROM events WHERE id=?)", (row["id"], digest([project, key]))).fetchone():
        return None
    return digest([row["id"], key]), key


def _merge(runtime, project, conversation, agent, task, key, body, created):
    """Restore only a missing receipt. A native result or correction always wins."""
    from .runtime import digest, encode

    _, operation, kind, name, capture, input_digest = body
    db = runtime.db
    epoch = runtime.session_epoch()
    ident = digest([project, "codex-receipt-v1", key])
    if db.execute("SELECT 1 FROM events WHERE id=?", (ident,)).fetchone():
        return
    prior = db.execute("SELECT * FROM operations WHERE project=? AND id=?", (project, operation)).fetchone()
    pre = kind == "PreToolUse"
    if prior:
        if (pre or prior["conversation"] != conversation or prior["agent"] != agent
                or prior["host_epoch"] != epoch or prior["state"] not in {"started", "running"}
                or prior["decision"] != "observed" or prior["conflict"]
                or (name and prior["tool_name"] and prior["tool_name"] != name)):
            return
        task = tuple(prior[k] for k in ("task_id", "task_revision", "task_write_version",
                                        "execution_epoch", "assignment_id"))
    elif not pre:
        task = (None,) * 5  # A Post without a Pre cannot borrow today's task.
    if db.execute("SELECT 1 FROM events INDEXED BY events_operation WHERE project=? AND operation=? AND "
                  "(outcome='invalidated' OR (type=? AND capture_digest=?) OR "
                  "(tool_input_digest IS NOT NULL AND tool_input_digest!=?)) LIMIT 1",
                  (project, operation, kind, capture, input_digest)).fetchone():
        return
    task_id, revision, version, execution, assignment = task
    decision = "observed" if pre or prior else "unobserved"
    payload = {"truncated": True, "receipt_only": True, "host_epoch": epoch,
               "agent_identity_known": bool(agent), "tool_name": name}
    if pre:
        payload["control_decision"] = {"decision": decision, "reason": "observe_mode_receipt"}
    # No business proof, evidence projection, file stat, retrieval, or model wake.
    db.execute("INSERT INTO events(id,project,conversation,task_id,task_revision,agent,operation,type,outcome,"
               "payload,created,task_write_version,execution_epoch,assignment_id,capture_digest,tool_input_digest) "
               "VALUES(?,?,?,?,?,?,?,?,'unknown',?,?,?,?,?,?,?)",
               (ident, project, conversation, task_id, revision, agent, operation, kind, encode(payload),
                created, version, execution, assignment, capture, input_digest))
    if prior:
        # A partial receipt cannot close a confirmed background operation.
        if prior["state"] == "started":
            db.execute("UPDATE operations SET state='unknown',last_event=? WHERE project=? AND id=?",
                       (ident, project, operation))
    else:
        db.execute("INSERT INTO operations(project,id,conversation,task_id,task_revision,agent,state,last_event,"
                   "host_epoch,task_write_version,execution_epoch,assignment_id,decision,observation,conflict,tool_name) "
                   "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,'unknown',0,?)",
                   (project, operation, conversation, task_id, revision, agent, "started" if pre else "unknown",
                    ident, epoch, version, execution, assignment, decision, name))
    runtime._metric(project, "codex_receipt_recovered")


def _recover(runtime, project, raw, binding, owner, rows, operation, capture):
    from .runtime import digest

    conversation, agent = raw["session_id"], raw.get("agent_id")
    guard, task = _boundary(runtime, project, conversation, agent, binding)
    interrupt = None
    for key, created, data in rows:
        try:
            body = json.loads(data)
            if not isinstance(body, list) or not body or digest([owner, body]) != key:
                raise ValueError("invalid receipt")
            is_interrupt = len(body) == 4 and body[1] == _INTERRUPT
            if not guard or guard != body[0] or not time.time() - TTL <= created <= time.time():
                # Another callback may already have committed this batch and
                # fenced the task. A lost/racing acknowledgement isn't a loss.
                ident = body[3] if is_interrupt else digest([project, "codex-receipt-v1", key])
                if _HASH.fullmatch(ident) and runtime.db.execute(
                        "SELECT 1 FROM events WHERE id=? AND project=? AND conversation=? AND agent IS ?",
                        (ident, project, conversation, agent)).fetchone():
                    continue
                raise ValueError("stale receipt")
            if is_interrupt:
                anchor = _interrupt_anchor(runtime, project, conversation, task) if agent is None else None
                if not anchor or anchor[0] != body[2] or digest([project, anchor[1]]) != body[3]:
                    raise ValueError("stale interrupt")
                interrupt = (anchor[1], created)
                continue
            _, op, kind, name, identity, signature = body
            if (kind not in _TOOLS or not _HASH.fullmatch(op) or not _HASH.fullmatch(identity)
                    or (signature is not None and not _HASH.fullmatch(signature))
                    or not _NAME.fullmatch(name) or interrupt and created > interrupt[1]):
                raise ValueError("invalid tool receipt")
        except _ERRORS:
            runtime._metric(project, "codex_receipt_discarded")
            continue
        if op == operation and kind == raw["hook_event_name"] and identity == capture.identity:
            continue  # Same native callback arrived again. Give it the full capture.
        if not interrupt:
            _merge(runtime, project, conversation, agent, task, key, body, created)
            continue
        # A failed optional tool projection must not roll back a verified
        # pause. Once fenced, this old receipt cannot be retried safely.
        runtime.db.execute("SAVEPOINT interrupt_tool_receipt")
        try:
            _merge(runtime, project, conversation, agent, task, key, body, created)
        except _ERRORS:
            runtime.db.execute("ROLLBACK TO interrupt_tool_receipt")
            runtime._metric(project, "codex_receipt_discarded")
        finally:
            runtime.db.execute("RELEASE interrupt_tool_receipt")
    if interrupt:
        # Earlier tool metadata in this batch still belongs to the old task.
        # Fence it before the next live callback can bind its own operation.
        event_key, created = interrupt
        _, fresh = runtime._event(project, conversation, "Interrupt",
            {"receipt_only": True, "observed_at": created, "host_epoch": runtime.session_epoch()},
            event_id=event_key, task_id=task[0], task_revision=task[1])
        if fresh:
            runtime._apply_interrupt(project, conversation, None)
            runtime._metric(project, "codex_interrupt_recovered")


def _record_slow_writer(runtime, project, kind, wait_ms, held_ms):
    """Keep legacy totals and the bounded per-hook breakdown in one statement."""
    if wait_ms < SLOW_MS and held_ms < SLOW_MS:
        return
    from .event_capture import HOOK_KINDS
    values = {}
    if wait_ms >= SLOW_MS:
        values.update(writer_slow=1, writer_wait_ms=wait_ms)
    if held_ms >= SLOW_MS:
        values.update(writer_long=1, writer_held_ms=held_ms)
    # No session, tool, or arbitrary input in metric names.
    suffixes = ("", "_" + kind) if kind in HOOK_KINDS else ("",)
    rows = [(project, "codex_" + name + suffix, value)
            for name, value in values.items() for suffix in suffixes]
    runtime.db.execute("INSERT INTO metrics VALUES " + ",".join(["(?,?,?)"] * len(rows))
                       + " ON CONFLICT(project,name) DO UPDATE SET value=value+excluded.value",
                       [field for row in rows for field in row])


@contextmanager
def event_transaction(runtime, project, raw, binding, operation, capture):
    """Acknowledge a batch only after its primary transaction has committed."""
    from .runtime import digest

    if (runtime.host != "codex"
            or not binding or not binding.get("receipt_digest")
            or runtime.config["enforce_task_policy"] or not runtime.owns_conversation(raw["session_id"])):
        with runtime.transaction(event_write=True):
            yield
        return
    path = runtime.home / JOURNAL
    conversation, agent = raw["session_id"], raw.get("agent_id")
    owner = digest(project) + digest([runtime._session_scope(), conversation, agent])
    rows, guard, staged = [], None, None
    try:
        if raw["hook_event_name"] == "Interrupt":
            # No journal reads or waits on the three-second interrupt path.
            if agent is None and isinstance(raw.get("turn_id"), str):
                from .admin_routing import _read_snapshot
                with _read_snapshot(runtime):
                    guard, task = _boundary(runtime, project, conversation, agent, binding)
                    anchor = _interrupt_anchor(runtime, project, conversation, task, raw["turn_id"])
                    if guard and anchor:
                        staged = [guard, _INTERRUPT, anchor[0], digest([project, anchor[1]])]
        else:
            name = raw.get("tool_name")
            if (capture and operation and isinstance(raw["tool_use_id"], str) and raw["tool_use_id"].strip()
                    and isinstance(name, str) and _NAME.fullmatch(name)):
                guard, _ = _boundary(runtime, project, conversation, agent, binding)
                if guard:
                    staged = [guard, operation, raw["hook_event_name"], name, capture.identity, capture.input_digest]
            rows = _pending(path, owner, operation, raw["hook_event_name"])
    except _ERRORS:
        pass  # A journal fault must not prevent a normal callback.
    entered = False
    started = time.monotonic()
    try:
        with runtime.transaction(event_write=True):
            entered = True
            acquired = time.monotonic()
            wait_ms = int((acquired - started) * 1000)
            if rows:
                runtime.db.execute("SAVEPOINT deferred_receipts")
                try:
                    _recover(runtime, project, raw, binding, owner, rows, operation, capture)
                except _ERRORS:
                    runtime.db.execute("ROLLBACK TO deferred_receipts")
                    rows = []
                finally:
                    runtime.db.execute("RELEASE deferred_receipts")
            yield
            held_ms = int((time.monotonic() - acquired) * 1000)
            try:
                _record_slow_writer(runtime, project, raw["hook_event_name"], wait_ms, held_ms)
            except sqlite3.Error:
                if not runtime.db.in_transaction:
                    raise
    except sqlite3.OperationalError as exc:
        if entered or not staged or not is_busy_error(exc):
            raise
        try:
            if _stage(path, owner, staged):
                raise ReceiptStaged from None
        except _ERRORS:
            pass
        raise
    try:
        _ack(path, [key for key, _, _ in rows])
    except _ERRORS:
        pass  # Stable ids make a crash between COMMIT and acknowledgement safe.
