"""Antigravity 原生事件适配；仅采集约定的公开字段，不保留模型内部思考。

原生只有轨迹内序号，没有可验证的工具调用 UUID。持久台账隔离编号回退、
重复投递和矛盾输入；无法确定归属的完成事件不绑定当前任务。
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import time

from .runtime import ContractError, clean, clip, digest, encode
from .public_observations import observed_public
from .sqlite_policy import hook_writes


EVENTS = {"PreInvocation", "PostInvocation", "PreToolUse", "PostToolUse", "Stop"}
MODES = {"observe", "enforce"}
PATH_FIELDS = ("Cwd", "AbsolutePath", "TargetFile", "DirectoryPath", "SearchDirectory", "SearchPath")
RECOVERY_TOOLS = {"mcp__agent_learning__" + name for name in (
    "knowledge_search", "knowledge_read", "work_memory_search", "work_memory_read",
    "session_context", "task_update", "case_feedback", "knowledge_use", "learning_status")}
PUBLIC_TEXT_MAX_CHARS = 16000


def _public_field(raw, field):
    """仅接收宿主明确提供的公开字符串；不解析对象或回读对话文件。"""
    value = raw.get(field)
    coverage = {"available": isinstance(value, str), "truncated": False, "source": "native_hook",
                "full_original_available": False}
    if not isinstance(value, str):
        coverage["reason"] = "missing" if field not in raw else "unsupported_type"
        return None, coverage
    if not value.strip():
        coverage.update(available=False, reason="empty")
        return None, coverage
    # 先脱敏再裁剪；截断不能留下半个未脱敏的凭据。
    value = clean(value)
    coverage["truncated"] = len(value) > PUBLIC_TEXT_MAX_CHARS
    coverage["full_original_available"] = not coverage["truncated"]
    return clip(value, PUBLIC_TEXT_MAX_CHARS), coverage


def _native_user_position(records, user, initial):
    """Prove this visible user could be the last user at a native Pre boundary."""
    if type(initial) is not int or user["step_index"] >= initial:
        return False
    trailing = [item for item in records if user["step_index"] < item["step_index"] < initial]
    return (len(trailing) == initial - user["step_index"] - 1
            and all(item["step_index"] == user["step_index"] + index + 1
                    for index, item in enumerate(trailing))
            and all((item["type"], item["source"], item["status"]) ==
                    ("EPHEMERAL_MESSAGE", "SYSTEM_SDK", "DONE") for item in trailing))


def _native_digest(observed):
    # Optional public capture and local diagnostics cannot change native replay
    # identity, including compatibility with receipts from before this reader.
    return "v2:" + digest({key: value for key, value in observed.items() if key not in {
        "modelName", "lastUserInput", "finalModelOutput", "capture_coverage",
        "host_epoch", "generation", "public_window", "delivery_recovery_reason",
        "proven_public_response_event"}})


def _terminal_stop(observed):
    coverage = observed["capture_coverage"]
    return (observed["fullyIdle"] and not observed["error"]
            and observed["terminationReason"] in {"model_stop", "NO_TOOL_CALL"}
            and coverage.get("workspace_association") == "installed_workspace"
            and coverage.get("trajectory_identity") == "current")


def _complete_stop_text(observed):
    coverage = observed["capture_coverage"].get("finalModelOutput", {})
    text = observed.get("finalModelOutput")
    if (isinstance(text, str) and text.strip() and _terminal_stop(observed)
            and coverage.get("full_original_available") is True and coverage.get("truncated") is False):
        return text
    return None


def _stop_receipt_proof(receipt):
    try:
        output = json.loads(receipt["output"])
    except (TypeError, ValueError):
        return None
    return output.get("phase_stop") if isinstance(output, dict) else None


def install_storage(runtime):
    """由 Runtime 迁移事务调用；各安装共用台账，不在源码保存运行记录。"""
    runtime.db.execute("""CREATE TABLE IF NOT EXISTS antigravity_trajectories(
        project TEXT NOT NULL,conversation TEXT NOT NULL,generation INTEGER NOT NULL DEFAULT 1,
        last_invocation INTEGER NOT NULL DEFAULT -1,last_steps INTEGER NOT NULL DEFAULT -1,
        max_step INTEGER NOT NULL DEFAULT -1,ambiguous INTEGER NOT NULL DEFAULT 0,
        reset_generation INTEGER NOT NULL DEFAULT 1,
        PRIMARY KEY(project,conversation))""")
    runtime.db.execute("""CREATE TABLE IF NOT EXISTS antigravity_steps(
        project TEXT NOT NULL,conversation TEXT NOT NULL,generation INTEGER NOT NULL,
        step_index INTEGER NOT NULL,operation_key TEXT NOT NULL,fingerprint TEXT NOT NULL,
        host_epoch INTEGER NOT NULL,closed INTEGER NOT NULL DEFAULT 0,
        conflict INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(project,conversation,generation,step_index))""")
    runtime.db.execute("""CREATE TABLE IF NOT EXISTS antigravity_receipts(
        project TEXT NOT NULL,conversation TEXT NOT NULL,event_key TEXT NOT NULL,
        kind TEXT NOT NULL,host_epoch INTEGER NOT NULL,generation INTEGER NOT NULL,
        raw_digest TEXT NOT NULL DEFAULT '',
        task_signature TEXT NOT NULL,output TEXT NOT NULL DEFAULT '{}',
        state TEXT NOT NULL DEFAULT 'pending',created REAL NOT NULL,
        PRIMARY KEY(project,conversation,event_key))""")
    runtime.db.execute("""CREATE TABLE IF NOT EXISTS antigravity_faults(
        project TEXT NOT NULL,conversation TEXT NOT NULL,signature TEXT NOT NULL,
        host_epoch INTEGER NOT NULL,query TEXT NOT NULL,state TEXT NOT NULL DEFAULT 'pending',
        created REAL NOT NULL,PRIMARY KEY(project,conversation,signature))""")
    # 开发期隔离数据库可能来自前一份适配器；只补列，不改原始回执。
    for table, column, declaration in (("antigravity_trajectories", "reset_generation", "INTEGER NOT NULL DEFAULT 1"),
                                       ("antigravity_receipts", "raw_digest", "TEXT NOT NULL DEFAULT ''")):
        if column not in {row[1] for row in runtime.db.execute("PRAGMA table_info(" + table + ")")}:
            runtime.db.execute("ALTER TABLE " + table + " ADD COLUMN " + column + " " + declaration)
    runtime.db.execute("CREATE INDEX IF NOT EXISTS antigravity_receipt_raw ON antigravity_receipts(project,conversation,raw_digest)")
    runtime.db.execute("CREATE INDEX IF NOT EXISTS antigravity_receipt_recency ON "
                       "antigravity_receipts(project,kind,host_epoch,created DESC,event_key DESC)")
    runtime.db.execute("CREATE INDEX IF NOT EXISTS antigravity_pending_stop ON antigravity_receipts"
                       "(project,conversation,host_epoch,generation,created) "
                       "WHERE kind='Stop' AND state='pending'")
    from .antigravity_stop_diagnostics import install
    install(runtime)


def _number(raw, field):
    value = raw.get(field)
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 2 ** 53 - 1:
        raise ContractError("antigravity_invalid_" + field)
    return value


def _absolute(value):
    if (not isinstance(value, str) or not value.strip() or "\0" in value
            or not Path(value).is_absolute()):
        raise ContractError("antigravity_absolute_workspace_required")
    return Path(value).resolve()


def _path_key(value):
    return os.path.normcase(str(value))


def _local_uri(value):
    """Decode once. Do not resolve remote authorities or UNC aliases."""
    from urllib.parse import unquote, urlsplit
    parsed = urlsplit(value)
    decoded = unquote(parsed.path, errors="strict")
    if (parsed.scheme != "file" or parsed.netloc not in {"", "localhost"}
            or parsed.query or parsed.fragment or not decoded.startswith("/")
            or decoded.startswith("//") or "\\" in decoded or "\0" in decoded
            or ".." in decoded.split("/")):
        raise ValueError
    if os.name == "nt" and decoded[2:3] == ":":
        decoded = decoded[1:]
    path = Path(decoded)
    if not path.is_absolute():
        raise ValueError
    return path


def _mounted_workspace(value):
    if not isinstance(value, str) or not value.lower().startswith("file:"):
        return _absolute(value)
    try:
        from .install_update import safe_path
        path = safe_path(_local_uri(value))
        if not path.is_dir():
            raise ValueError
        return path
    except (ContractError, OSError, ValueError, RuntimeError):
        raise ContractError("antigravity_absolute_workspace_required") from None


def _within(path, root):
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def reset_session(runtime, workspace, native_conversation):
    """受信 CLI 专用；编号重置须使旧句柄、执行许可和查询缓存失效。"""
    if runtime.host != "antigravity":
        raise ContractError("antigravity_host_required")
    project = runtime.project(_absolute(str(workspace)))
    conversation = runtime.host_conversation(native_conversation)
    with runtime.transaction():
        runtime.bind_session(project, conversation)
        runtime.admin_observe_model(project, conversation, active=False)
        runtime.db.execute("INSERT OR IGNORE INTO antigravity_trajectories(project,conversation) VALUES(?,?)", (project, conversation))
        runtime.db.execute("UPDATE antigravity_trajectories SET generation=generation+1,reset_generation=generation+1,"
                           "last_invocation=-1,last_steps=-1,max_step=-1,ambiguous=0 WHERE project=? AND conversation=?", (project, conversation))
        runtime.db.execute("DELETE FROM context_access WHERE project=? AND conversation=?", (project, conversation))
        for table in ("contexts", "subagent_contexts"):
            runtime.db.execute(f"UPDATE {table} SET epoch=epoch+1,injected='[]',last_query='',retrieval_signature='',retrieval_refs='[]' "
                               "WHERE project=? AND conversation=?", (project, conversation))
        runtime.db.execute("UPDATE antigravity_faults SET state='superseded' WHERE project=? AND conversation=? AND state='pending'", (project, conversation))
        runtime._execution_fence(project, conversation, "antigravity_trusted_session_reset", pause=True)
        generation = runtime.db.execute("SELECT generation FROM antigravity_trajectories WHERE project=? AND conversation=?", (project, conversation)).fetchone()[0]
        runtime._event(project, conversation, "AntigravitySessionReset", {"generation": generation})
        return {"project_id": project, "conversation_id": conversation, "generation": generation,
                "rebind_required": True, "execution_approval_required": True}


class AntigravityAdapter:
    def __init__(self, runtime, workspace, hook_mode=None):
        self.runtime = runtime
        self.workspace = _absolute(str(workspace))
        self.mode = hook_mode or ("enforce" if runtime.config["enforce_task_policy"] else "observe")
        if self.mode not in MODES:
            raise ContractError("antigravity_invalid_hook_mode")
        if getattr(runtime, "host", "antigravity") != "antigravity":
            raise ContractError("antigravity_host_required")
        # 由固定入口选择正常守卫与故障策略，不让原生 JSON 覆盖。
        runtime.config["enforce_task_policy"] = self.mode == "enforce"

    def _epoch(self):
        return self.runtime.session_epoch()

    def _common(self, raw):
        if not isinstance(raw, dict):
            raise ContractError("antigravity_input_object_required")
        native = raw.get("conversationId")
        if (not isinstance(native, str) or not native.strip() or "\0" in native
                or len(native) > 200):
            raise ContractError("antigravity_conversation_required")
        paths = raw.get("workspacePaths")
        if not isinstance(paths, list) or not 1 <= len(paths) <= 64:
            raise ContractError("antigravity_workspace_paths_required")
        mounted = list(dict.fromkeys(_mounted_workspace(item) for item in paths))
        if _path_key(self.workspace) not in {_path_key(item) for item in mounted}:
            raise ContractError("antigravity_installed_workspace_not_mounted")
        project = self.runtime.project(self.workspace)
        conversation = self.runtime.host_conversation(native)
        return project, conversation, mounted

    def _observable(self, kind, raw):
        value = {"kind": kind}
        if kind in {"PreToolUse", "PostToolUse"}:
            tool = raw.get("toolCall")
            if (not isinstance(tool, dict) or not isinstance(tool.get("name"), str)
                    or not tool["name"].strip() or len(tool["name"]) > 200
                    or not isinstance(tool.get("args"), dict)):
                raise ContractError("antigravity_tool_call_required")
            value.update(toolCall={"name": tool["name"], "args": tool["args"]},
                         stepIdx=_number(raw, "stepIdx"))
            if kind == "PostToolUse":
                error = raw.get("error", "")
                if not isinstance(error, str):
                    raise ContractError("antigravity_error_must_be_string")
                value["error"] = error
        elif kind in {"PreInvocation", "PostInvocation"}:
            value.update(invocationNum=_number(raw, "invocationNum"),
                         initialNumSteps=_number(raw, "initialNumSteps"))
            field = "lastUserInput" if kind == "PreInvocation" else "finalModelOutput"
            text, coverage = _public_field(raw if kind == "PreInvocation" else {}, field)
            value["capture_coverage"] = {field: coverage, "native_message_id_available": False}
            if text is not None:
                value[field] = text
        else:
            reason = raw.get("terminationReason")
            if not isinstance(reason, str) or not reason.strip() or not isinstance(raw.get("fullyIdle"), bool):
                raise ContractError("antigravity_stop_state_required")
            error = raw.get("error", "")
            if not isinstance(error, str):
                raise ContractError("antigravity_error_must_be_string")
            value.update(executionNum=_number(raw, "executionNum"),
                         terminationReason=reason, fullyIdle=raw["fullyIdle"], error=error)
            text, coverage = _public_field(raw, "finalModelOutput")
            value["capture_coverage"] = {"finalModelOutput": coverage}
            if text is not None:
                value["finalModelOutput"] = text
        # modelName is diagnostic metadata, never a query or an identity credential.
        if isinstance(raw.get("modelName"), str):
            value["modelName"] = raw["modelName"][:200]
        return value

    def _tool_workspace(self, tool, mounted):
        """显式安装根可以从多根中选择；没有工具资源时不猜其项目。"""
        arguments, paths = tool["args"], []
        for field in PATH_FIELDS:
            if field not in arguments:
                continue
            value = arguments[field]
            if not isinstance(value, str) or not value.strip() or "\0" in value:
                return False
            try:
                if value.lower().startswith("file:"):
                    path = _local_uri(value).resolve()
                else:
                    path = Path(value)
                    path = (path if path.is_absolute() else self.workspace / path).resolve()
            except (ContractError, ValueError, OSError, RuntimeError):
                return False
            paths.append(path)
        if paths and any(not _within(path, self.workspace) for path in paths):
            return False
        return bool(paths) or len(mounted) == 1

    @staticmethod
    def _task_snapshot_signature(task):
        return digest([task[key] for key in ("id", "revision", "write_version", "execution_epoch", "status")]) if task else digest(None)

    def _task_signature(self, project, conversation):
        return self._task_snapshot_signature(self.runtime.task(project, conversation))

    def _receipt_signatures(self, project, conversation, event):
        task = self.runtime.task(project, conversation)
        task_signature = self._task_snapshot_signature(task)
        if event != "PreInvocation":
            return task_signature, task_signature, None
        manifest = list(self.runtime.db.execute(
            "SELECT generation,revocation_epoch,source_epoch FROM projects WHERE id=?", (project,)).fetchone())
        # 原生回执保留精确写入版本。普通历史复用同一合同，进度写入不刷新全文。
        history_task = [task[key] for key in ("id", "revision", "execution_epoch", "status")] if task else None
        return digest([task_signature, manifest]), task_signature, digest([history_task, manifest])

    def _assert_phase(self, project, conversation, epoch, generation, task_signature=None):
        """在调用者写事务内核对快照；旧回调不能穿过换号、重置或任务切换。"""
        self.runtime.assert_session_epoch(epoch)
        row = self.runtime.db.execute("SELECT generation FROM antigravity_trajectories WHERE project=? AND conversation=?",
                                      (project, conversation)).fetchone()
        if not row or row[0] != generation:
            raise ContractError("context_changed: native trajectory was reset")
        if task_signature is not None and self._task_signature(project, conversation) != task_signature:
            raise ContractError("context_changed: native task changed during hook")

    def _trajectory(self, project, conversation, observed):
        self.runtime.db.execute("INSERT OR IGNORE INTO antigravity_trajectories(project,conversation) VALUES(?,?)",
                                (project, conversation))
        row = dict(self.runtime.db.execute("SELECT * FROM antigravity_trajectories WHERE project=? AND conversation=?",
                                          (project, conversation)).fetchone())
        if observed["kind"] == "PreInvocation":
            steps, invocation = observed["initialNumSteps"], observed["invocationNum"]
            # 序号回退没有可信轨迹 ID；永久隔离这一会话，不恢复旧执行许可。
            regression = (steps < row["last_steps"] or steps < row["max_step"])
            if regression and not row["ambiguous"]:
                row["generation"] += 1
                row["ambiguous"] = 1
                self.runtime._execution_fence(project, conversation, "antigravity_trajectory_ambiguous")
                self.runtime.admin_observe_model(project, conversation, active=False)
            self.runtime.db.execute("UPDATE antigravity_trajectories SET generation=?,ambiguous=?,last_invocation=?,last_steps=? "
                                    "WHERE project=? AND conversation=?",
                                    (row["generation"], row["ambiguous"], invocation, steps, project, conversation))
        return row

    def _step(self, project, conversation, observed, trajectory, epoch):
        index = observed["stepIdx"]
        # 脱敏只应用于记录正文；实际输入变化必须仍能触发同序号冲突。
        fingerprint = digest(observed["toolCall"])
        generation = trajectory["generation"]
        row = self.runtime.db.execute("SELECT * FROM antigravity_steps WHERE project=? AND conversation=? "
                                      "AND generation=? AND step_index=?", (project, conversation, generation, index)).fetchone()
        conflict = bool(row and (row["conflict"] or row["fingerprint"] != fingerprint))
        if not row:
            operation = digest(["antigravity", conversation, generation, index])
            self.runtime.db.execute("INSERT INTO antigravity_steps(project,conversation,generation,step_index,operation_key,fingerprint,host_epoch) "
                                    "VALUES(?,?,?,?,?,?,?)", (project, conversation, generation, index, operation, fingerprint, epoch))
        else:
            operation = row["operation_key"]
            if conflict:
                self.runtime.db.execute("UPDATE antigravity_steps SET conflict=1 WHERE project=? AND conversation=? AND generation=? AND step_index=?",
                                        (project, conversation, generation, index))
        self.runtime.db.execute("UPDATE antigravity_trajectories SET max_step=MAX(max_step,?) WHERE project=? AND conversation=?",
                                (index, project, conversation))
        if observed["kind"] == "PostToolUse":
            self.runtime.db.execute("UPDATE antigravity_steps SET closed=1 WHERE project=? AND conversation=? AND generation=? AND step_index=?",
                                    (project, conversation, generation, index))
        return operation, conflict, bool(row and row["host_epoch"] != epoch)

    def _deny(self, reason):
        return {"decision": "deny", "reason": "Agent Learning: " + reason}

    def _record_unassociated(self, project, conversation, observed, event_key, reason, phase_guard):
        identity = ["antigravity", conversation, event_key]
        legacy = ["antigravity", event_key]
        prior = self.runtime.db.execute("SELECT conversation FROM events WHERE id=?",
                                       (digest([project, legacy]),)).fetchone()
        if prior and prior["conversation"] == conversation:
            identity = legacy
        self.runtime.record_event(project, conversation, "Antigravity" + observed["kind"],
                                  {**observed, "association": "unassociated", "reason": reason},
                                  event_id=identity, _phase_guard=phase_guard)

    def _orphan_fault(self, project, conversation, epoch, normalized):
        r = self.runtime
        current = r.task(project, conversation)
        if current:
            r._queue_fault(project, conversation, None, current, epoch, normalized)
            return
        # 没有任务时也能补查真实错误；独立队列没有伪造任务身份。
        from .event_capture import visible_tool_result
        response = encode(visible_tool_result(normalized["tool_response"]))
        query = normalized["tool_name"] + " " + response[:1000]
        signature = digest([epoch, query])
        count = r.db.execute("SELECT COUNT(*) FROM antigravity_faults WHERE project=? AND conversation=? AND host_epoch=? AND state='pending'",
                             (project, conversation, epoch)).fetchone()[0]
        if count < 3:
            r.db.execute("INSERT OR IGNORE INTO antigravity_faults VALUES(?,?,?,?,?,'pending',?)",
                         (project, conversation, signature, epoch, query, time.time()))
        r.db.execute("DELETE FROM antigravity_faults WHERE project=? AND conversation=? AND signature NOT IN "
                     "(SELECT signature FROM antigravity_faults WHERE project=? AND conversation=? ORDER BY created DESC LIMIT 32)",
                     (project, conversation, project, conversation))

    def _native_branch_anchor(self, project, conversation, observed, snapshot, user, epoch, generation,
                              previous_stop, *, native_user_digest=None):
        """A fresh Pre may rebind an exported branch to an exact native input.

        Public model text, ordinary history and inputs before the latest Stop
        cannot establish this anchor. Existing complete callbacks stay immutable.
        """
        r = self.runtime
        rows = r.db.execute(
            "SELECT id,payload,task_id,task_revision,execution_epoch FROM events "
            "WHERE project=? AND conversation=? AND type='AntigravityPublicInput' "
            "AND created>=? AND rowid>? ORDER BY created DESC,rowid DESC LIMIT 16",
            (project, conversation, previous_stop["created"] if previous_stop else 0,
             previous_stop["rowid"] if previous_stop else 0)).fetchall()
        task = r.task(project, conversation)
        task_identity = (task["id"], task["revision"], task["execution_epoch"]) if task else (None, None, None)
        user_digest = digest(clean(user["content"]))
        input_digest = native_user_digest or user_digest
        for row in rows:
            if (row["task_id"], row["task_revision"], row["execution_epoch"]) != task_identity:
                return None
            try:
                value = json.loads(row["payload"])
            except (TypeError, ValueError):
                return None
            if not isinstance(value, dict):
                return None
            coverage = value.get("capture_coverage", {})
            if not isinstance(coverage, dict):
                return None
            field = coverage.get("lastUserInput", {})
            if not isinstance(field, dict):
                return None
            invocation, initial = value.get("invocation_num"), value.get("initial_steps")
            if (value.get("host_epoch") != epoch or value.get("generation") != generation
                or coverage.get("workspace_association") != "installed_workspace"
                or coverage.get("trajectory_identity") != "current"
                or type(invocation) is not int or type(initial) is not int
                or observed["invocationNum"] <= invocation or observed["initialNumSteps"] < initial):
                return None
            pre_key = digest([epoch, generation, _native_digest({"kind": "PreInvocation",
                             "invocationNum": invocation, "initialNumSteps": initial})])
            if row["id"] != digest([project, ["antigravity-public-input", conversation, pre_key]]):
                return None
            receipt = r.db.execute("SELECT state,host_epoch,generation,task_signature,created FROM antigravity_receipts "
                "WHERE project=? AND conversation=? AND event_key=? AND kind='PreInvocation'",
                (project, conversation, pre_key)).fetchone()
            if not receipt or tuple(receipt)[:3] != ("complete", epoch, generation):
                return None
            if value.get("public_input_digest") not in (None, input_digest):
                return None
            complete = (field.get("available") is True and field.get("truncated") is False
                        and field.get("full_original_available") is True
                        and value.get("public_input_digest") == input_digest)
            window = r.db.execute("SELECT payload FROM events WHERE project=? AND conversation=? "
                "AND id=? AND type='AntigravityPublicWindow'",
                (project, conversation, digest([project, ["antigravity-public-window", conversation, pre_key]]))).fetchone()
            if window:
                try:
                    saved = json.loads(window[0])
                except (TypeError, ValueError):
                    return None
                if (not complete or not isinstance(saved, dict) or saved.get("version") != 2
                    or saved.get("host_epoch") != epoch or saved.get("generation") != generation
                    or saved.get("pre_receipt_key") != pre_key
                    or saved.get("pre_receipt_signature") != receipt["task_signature"]
                    or saved.get("user_step") != user["step_index"] or saved.get("user_digest") != user_digest
                    or saved.get("native_user_digest", user_digest) != input_digest
                    or saved.get("file_identity") != snapshot["file_identity"]
                    or saved.get("path_digest") != snapshot["path_digest"]):
                    return None
                same_branch = saved.get("branch_identity") == snapshot["branch_identity"]
                if same_branch and saved.get("branch_identity"):
                    started = saved.get("user_started")
                    if type(started) not in (int, float) or not 0 <= started <= receipt["created"]:
                        started = receipt["created"]
                    return "same_branch", started
                if field.get("source") == "native_hook" and not (native_user_digest or snapshot.get("prefix_conflict_discarded")):
                    return "legacy_branch", None
                return None
            public_window = value.get("public_window", {})
            transient = isinstance(public_window, dict) and public_window.get("reason") in (
                "transcript_changed_during_read", "transcript_unavailable", "transcript_incomplete_line",
                "transcript_read_deadline",
            )
            if native_user_digest and value.get("transcript_path_digest") != snapshot["path_digest"]:
                return None
            if (complete and field.get("source") == "native_hook" and (transient or not native_user_digest)
                    and _native_user_position(snapshot["records"], user, initial)):
                # A native Pre can arrive before its export. The complete raw
                # input digest and original step position prove the later read.
                return "native_position", receipt["created"]
            if not transient:
                return None
        return None

    def _transcript_public(self, project, conversation, observed, raw,
                           epoch, generation, phase_guard, *, _snapshot=None):
        """Public input/response recovery uses the native invocation pair only.

        PostInvocation proves a model invocation, not completion of the user's
        task or execution. It must never manufacture a Stop or a review phase.
        """
        from .antigravity_transcript import declared_path_digest, exported_user_request, read_public
        before = observed["kind"] == "PreInvocation"
        field = "lastUserInput" if before else "finalModelOutput"
        native_prompt = before and field in raw
        if before:
            observed["public_window"] = {"available": False, "reason": "transcript_window_unbound"}
        if native_prompt and (not isinstance(raw[field], str) or not raw[field].strip()):
            observed["public_window"]["reason"] = (
                "native_prompt_empty" if isinstance(raw[field], str) else "native_prompt_unsupported_type")
            return
        coverage = {"available": False, "truncated": False, "full_original_available": False,
                    "source": "antigravity_transcript"}
        if not native_prompt:
            observed["capture_coverage"][field] = coverage
        def unavailable(reason):
            coverage["reason"] = reason
            if before:
                observed["public_window"]["reason"] = reason
        initial, invocation = observed["initialNumSteps"], observed["invocationNum"]
        pre_key = digest([epoch, generation, _native_digest({"kind": "PreInvocation",
                         "invocationNum": invocation, "initialNumSteps": initial})])
        window_id = digest([project, ["antigravity-public-window", conversation, pre_key]])
        if not before:
            # No transcript I/O for an orphan Post. These checks are repeated in
            # the guarded commit after the bounded file read.
            receipt = self.runtime.db.execute("SELECT state FROM antigravity_receipts WHERE project=? "
                "AND conversation=? AND event_key=? AND host_epoch=? AND generation=?",
                (project, conversation, pre_key, epoch, generation)).fetchone()
            if (receipt is None or receipt["state"] != "complete"
                    or not self.runtime.db.execute("SELECT 1 FROM events WHERE project=? AND id=? "
                        "AND conversation=? AND type='AntigravityPublicWindow'",
                        (project, window_id, conversation)).fetchone()):
                coverage["reason"] = "transcript_window_unbound"
                return
        snapshot = read_public(raw) if _snapshot is None else _snapshot
        if not snapshot["available"]:
            unavailable(snapshot["reason"])
            if before:
                observed["_transcript_path_digest"] = declared_path_digest(raw)
            return
        with self.runtime.transaction():
            phase_guard()
            records = snapshot["records"]
            users = [item for item in records if item["type"] == "USER_INPUT"
                     and item["source"] == "USER_EXPLICIT" and item["status"] == "DONE"
                     and isinstance(item.get("content"), str) and item["content"].strip()]
            user = users[-1] if users else None
            if user is None:
                unavailable("transcript_user_boundary_missing")
                return
            user_digest = digest(clean(user["content"]))
            if before:
                trailing = [item for item in records if item["step_index"] >= initial]
                # Other hooks may already have written transient system steps.
                # Their bodies are excluded by the reader. New user, model,
                # tool or unknown steps still make the native window uncertain.
                if (user["step_index"] >= initial or any(
                        (item["type"], item["source"], item["status"]) !=
                        ("EPHEMERAL_MESSAGE", "SYSTEM_SDK", "DONE") for item in trailing)):
                    unavailable("transcript_ahead_of_invocation")
                    return
                exported_request = None if user.get("truncated") else exported_user_request(user["content"])
                native_user_digest = None
                native_coverage = observed["capture_coverage"].get(field, {})
                complete_native = (native_prompt and native_coverage.get("full_original_available") is True
                                   and not user.get("truncated"))
                if native_prompt:
                    direct_digest = digest(clean(raw[field]))
                    if direct_digest != user_digest:
                        if not complete_native or exported_request != raw[field]:
                            unavailable("transcript_native_prompt_mismatch")
                            return
                        native_user_digest = direct_digest
                elif exported_request:
                    native_user_digest = digest(clean(exported_request))
                previous_stop = self.runtime.db.execute("SELECT rowid,id,created,json_extract(payload,'$.executionNum') AS execution_num,"
                    "json_extract(payload,'$.host_epoch') AS host_epoch,json_extract(payload,'$.generation') AS generation "
                    "FROM events WHERE project=? AND conversation=? "
                    "AND type='AntigravityStop' ORDER BY created DESC,id DESC LIMIT 1", (project, conversation)).fetchone()
                prior_stop_id = previous_stop["id"] if previous_stop else None
                prior_user = self._native_branch_anchor(project, conversation, observed, snapshot, user, epoch, generation,
                    previous_stop, native_user_digest=native_user_digest) if not user.get("truncated") else None
                prior_kind, user_started = prior_user or (None, None)
                if not native_prompt and not prior_user:
                    native_user_digest = None
                user_at_start = _native_user_position(records, user, initial)
                # A contract update can invalidate the old public transcript
                # window. Compare this exact step only for deferred retrieval,
                # never to bind an input, response, fault or delivery.
                step_identity = digest([snapshot.get("path_digest"), snapshot.get("file_identity"),
                    snapshot.get("branch_identity"), user["step_index"], user_digest, prior_stop_id])
                if complete_native and snapshot.get("branch_identity"):
                    observed["_recall_step"] = step_identity
                if native_user_digest or snapshot.get("prefix_conflict_discarded"):
                    # After an ambiguous prefix, the first window must still
                    # align to the verified native start. Later callbacks can
                    # reuse the same public user and physical branch identity.
                    if user.get("truncated") or (not (complete_native and user_at_start) and not prior_user):
                        unavailable("transcript_window_unbound")
                        return
                elif snapshot.get("branch_recovered") and not native_prompt and not prior_user:
                    unavailable("transcript_window_unbound")
                    return
                receipt = self.runtime.db.execute("SELECT task_signature,created FROM antigravity_receipts "
                    "WHERE project=? AND conversation=? AND event_key=?", (project, conversation, pre_key)).fetchone()
                if receipt is None:
                    unavailable("transcript_pre_receipt_missing")
                    return
                predecessor = self.runtime.db.execute("SELECT payload FROM events WHERE project=? AND conversation=? "
                    "AND type='AntigravityPublicWindow' AND json_extract(payload,'$.version')=2 "
                    "AND json_extract(payload,'$.host_epoch')=? AND json_extract(payload,'$.generation')=? "
                    "AND json_extract(payload,'$.prior_stop_event') IS ? ORDER BY created DESC,id DESC LIMIT 1",
                    (project, conversation, epoch, generation, prior_stop_id)).fetchone()
                anchor = json.loads(predecessor[0]) if predecessor else {}
                window = {"version": 2, "host_epoch": epoch, "generation": generation,
                          "invocation_num": invocation, "initial_steps": initial,
                          "user_step": user["step_index"], "user_digest": user_digest,
                          "file_identity": snapshot["file_identity"], "path_digest": snapshot["path_digest"],
                          "task_signature": self._task_signature(project, conversation),
                          "pre_receipt_key": pre_key, "pre_receipt_signature": receipt["task_signature"],
                          "prior_stop_event": prior_stop_id,
                          "prompt_stop_event": self._prompt_archive_boundary(project, conversation),
                          "expected_execution_num": (previous_stop["execution_num"] + 1 if previous_stop
                              and previous_stop["host_epoch"] == epoch and previous_stop["generation"] == generation else None),
                          "execution_user_step": anchor.get("execution_user_step", user["step_index"]),
                          "execution_user_digest": anchor.get("execution_user_digest", user_digest)}
                if native_user_digest:
                    window["native_user_digest"] = native_user_digest
                verified_user = (snapshot.get("branch_identity") and not user.get("truncated")
                                 and ((user_at_start and (not native_prompt or complete_native))
                                      or prior_kind in ("same_branch", "native_position")))
                if verified_user:
                    window["user_started"] = receipt["created"] if user_started is None else user_started
                if snapshot.get("branch_identity"):
                    window["branch_identity"] = snapshot["branch_identity"]
                    if not anchor:
                        # Earlier native inputs may have had no public window
                        # at all. Recovery cannot turn the latest user into a
                        # new execution start while an older input is unclosed.
                        first = self.runtime.db.execute(
                            "SELECT payload FROM events WHERE project=? AND conversation=? "
                            "AND type='AntigravityPublicInput' "
                            "AND json_extract(payload,'$.host_epoch')=? "
                            "AND json_extract(payload,'$.generation')=? "
                            "AND json_extract(payload,'$.capture_coverage.lastUserInput.source')='native_hook' "
                            "AND rowid>COALESCE((SELECT rowid FROM events WHERE id=?),0) "
                            "ORDER BY rowid LIMIT 1", (project, conversation, epoch, generation, prior_stop_id)).fetchone()
                        if first:
                            original = json.loads(first[0])
                            original_field = original.get("capture_coverage", {}).get("lastUserInput", {})
                            if (original.get("public_input_digest") != (native_user_digest or user_digest)
                                    or original_field.get("full_original_available") is not True
                                    or original_field.get("truncated") is not False
                                    or not _native_user_position(snapshot["records"], user, original.get("initial_steps"))):
                                window["execution_user_step"] = None
                                window["execution_user_digest"] = None
                self.runtime._event(project, conversation, "AntigravityPublicWindow", window,
                    event_id=["antigravity-public-window", conversation, pre_key])
                observed["_prompt_archive_stop"] = window["prompt_stop_event"]
                observed["_history_boundary"] = step_identity
                if verified_user:
                    observed["_verified_user_boundary"] = observed["_history_boundary"]
                    observed["_verified_user_repeated"] = prior_kind == "same_branch"
                    observed["_verified_user_started"] = window["user_started"]
                observed["public_window"] = {"available": True, "reason": "bound",
                                             "trailing_system_steps": len(trailing)}
                if native_prompt:
                    return
                text, public_coverage = _public_field({field: exported_request if native_user_digest else user["content"]}, field)
                public_coverage.update(source="antigravity_transcript", step_index=user["step_index"])
                if native_user_digest:
                    public_coverage["native_match_verified"] = True
                if user.get("truncated"):
                    public_coverage.update(truncated=True, full_original_available=False,
                                           reason="transcript_content_truncated")
                observed[field], observed["capture_coverage"][field] = text, public_coverage
                return
            receipt = self.runtime.db.execute("SELECT state,task_signature FROM antigravity_receipts "
                "WHERE project=? AND conversation=? AND event_key=? AND host_epoch=? AND generation=?",
                (project, conversation, pre_key, epoch, generation)).fetchone()
            saved = self.runtime.db.execute("SELECT payload FROM events WHERE project=? AND id=? AND conversation=? "
                "AND type='AntigravityPublicWindow'", (project, window_id, conversation)).fetchone()
            if receipt is None or receipt["state"] != "complete" or saved is None:
                coverage["reason"] = "transcript_window_unbound"
                return
            try:
                window = json.loads(saved["payload"])
            except (ValueError, TypeError):
                coverage["reason"] = "transcript_window_invalid"
                return
            if not isinstance(window, dict):
                coverage["reason"] = "transcript_window_invalid"
                return
            trajectory = self.runtime.db.execute("SELECT last_invocation,last_steps FROM antigravity_trajectories "
                "WHERE project=? AND conversation=?", (project, conversation)).fetchone()
            if not trajectory or tuple(trajectory) != (invocation, initial):
                coverage["reason"] = "transcript_invocation_superseded"
                return
            if (window.get("host_epoch") != epoch or window.get("generation") != generation
                    or window.get("pre_receipt_signature") != receipt["task_signature"]):
                coverage["reason"] = "transcript_window_boundary_changed"
                return
            if window.get("task_signature") != self._task_signature(project, conversation):
                coverage["reason"] = "transcript_task_changed"
                return
            if (window.get("file_identity") != snapshot["file_identity"]
                    or window.get("path_digest") != snapshot["path_digest"]):
                coverage["reason"] = "transcript_file_changed"
                return
            legacy_normal = ("branch_identity" not in window and not snapshot.get("branch_recovered")
                             and not snapshot.get("head_omitted"))
            if not legacy_normal and window.get("branch_identity") != snapshot.get("branch_identity"):
                coverage["reason"] = "transcript_user_boundary_changed"
                return
            if (window.get("user_step") != user["step_index"] or window.get("user_digest") != user_digest
                    or any(item["type"] == "USER_INPUT" and item["step_index"] >= initial for item in records)):
                coverage["reason"] = "transcript_user_boundary_changed"
                return
            responses = [item for item in records if item["type"] == "PLANNER_RESPONSE"
                         and item["source"] == "MODEL" and item["step_index"] >= initial]
            if len(responses) != 1:
                coverage["reason"] = "transcript_response_window_ambiguous"
                return
            final = responses[0]
            if (final["status"] != "DONE" or not isinstance(final.get("content"), str)
                    or not final["content"].strip()):
                coverage["reason"] = "transcript_final_public_missing"
                return
            text, public_coverage = _public_field({field: final["content"]}, field)
            public_coverage.update(source="antigravity_transcript", step_index=final["step_index"],
                                   user_step=user["step_index"], execution_completion="unverified")
            if final.get("truncated"):
                public_coverage.update(truncated=True, full_original_available=False,
                                       reason="transcript_content_truncated")
            observed[field], observed["capture_coverage"][field] = text, public_coverage

    def _public_input(self, project, conversation, observed, event_key, phase_guard):
        """Keep a body's absence/coverage observable without retaining its text."""
        with self.runtime.transaction(event_write=True):
            phase_guard()
            identity = ["antigravity-public-input", conversation, event_key]
            task = self.runtime.task(project, conversation)
            coverage = observed["capture_coverage"]
            window = observed.get("public_window")
            if window is None:
                reason = ("trajectory_identity_ambiguous" if coverage.get("trajectory_identity") == "ambiguous"
                          else "workspace_association_unknown")
                window = {"available": False, "reason": reason}
            metadata = {key: observed[key] for key in ("host_epoch", "generation", "capture_coverage")}
            metadata.update(invocation_num=observed["invocationNum"], initial_steps=observed["initialNumSteps"],
                            public_window=window)
            if observed.get("_transcript_path_digest"):
                metadata["transcript_path_digest"] = observed["_transcript_path_digest"]
            text = observed.get("lastUserInput")
            if isinstance(text, str) and text.strip():
                # Coverage alone cannot prove that this exact public request
                # subsequently reached the capture store. Keep only its hash.
                metadata["public_input_digest"] = digest(text)
            prior = self.runtime.db.execute("SELECT payload FROM events WHERE project=? AND id=? "
                "AND type='AntigravityPublicInput' AND conversation=?",
                (project, digest([project, identity]), conversation)).fetchone()
            if prior:
                try:
                    previous = json.loads(prior["payload"])
                except (TypeError, ValueError):
                    previous = None
                if (isinstance(previous, dict) and "public_input_digest" not in previous
                        and previous == {key: value for key, value in metadata.items()
                                         if key != "public_input_digest"}):
                    # Only the absent optional field is compatible. Preserve
                    # legacy hashes; other changes retain the normal ID guard.
                    return
            self.runtime._event(project, conversation, "AntigravityPublicInput", metadata,
                event_id=identity,
                task_id=task["id"] if task else None, task_revision=task["revision"] if task else None,
                task_write_version=task["write_version"] if task else None,
                execution_epoch=task["execution_epoch"] if task else None)

    def _public_response(self, project, conversation, observed, event_key, phase_guard):
        with self.runtime.transaction(event_write=True):
            phase_guard()
            task = self.runtime.task(project, conversation)
            metadata = {key: observed[key] for key in ("host_epoch", "generation", "capture_coverage")}
            metadata.update(invocation_num=observed["invocationNum"], initial_steps=observed["initialNumSteps"],
                            completion="partial", execution_completion="unverified")
            text = observed.get("finalModelOutput")
            if isinstance(text, str) and text.strip():
                metadata["public_response_digest"] = digest(text)
            source, fresh = self.runtime._event(project, conversation, "AntigravityPublicResponse", metadata,
                event_id=["antigravity-public-response", conversation, event_key],
                task_id=task["id"] if task else None, task_revision=task["revision"] if task else None,
                task_write_version=task["write_version"] if task else None,
                execution_epoch=task["execution_epoch"] if task else None)
            if fresh and isinstance(text, str) and text.strip():
                # Existing progressive public segments preserve the full bounded
                # message. No Stop, delivery, AI summary or administrator wake.
                self.runtime._work_capture_public_segments(project, source, str(self.workspace), text,
                    "public_summary", "公开模型回复（阶段完成未验证）", "partial", observed["capture_coverage"],
                    {"last_assistant_message_truncated": observed["capture_coverage"]["finalModelOutput"]["truncated"]})
            return {}

    def _prompt_archive_boundary(self, project, conversation):
        row = self.runtime.db.execute(
            "SELECT id FROM events WHERE project=? AND conversation=? AND type='AntigravityStop' "
            "AND json_extract(payload,'$.fullyIdle')=1 ORDER BY created DESC,id DESC LIMIT 1",
            (project, conversation)).fetchone()
        return row[0] if row else None

    def _capture_prompt(self, project, conversation, observed, generation, epoch, phase_guard, mounted):
        """同一执行阶段重复提供的 lastUserInput 不是多条人工消息。"""
        text = observed.get("lastUserInput")
        if not isinstance(text, str) or not text.strip() or len(mounted) != 1:
            return
        with self.runtime.transaction(event_write=True):
            phase_guard()
            boundary = observed["_prompt_archive_stop"] if "_prompt_archive_stop" in observed else (
                self._prompt_archive_boundary(project, conversation))
            legacy_key = ["antigravity-public-prompt", epoch, generation,
                          boundary, digest(text)]
            key = ["antigravity-public-prompt", conversation, *legacy_key[1:]]
            # 同阶段后续 invocation 可以复用升级前已捕获的本会话消息；另一
            # 会话占用的旧 ID 则使用新身份，不借用或更改旧来源。
            prior = self.runtime.db.execute("SELECT conversation FROM events WHERE id=?",
                                           (digest([project, legacy_key]),)).fetchone()
            if prior and prior["conversation"] == conversation:
                key = legacy_key
            public_coverage = observed["capture_coverage"].get("lastUserInput", {})
            if public_coverage.get("native_match_verified"):
                # A recovered wrapper can reuse its exact native archive.
                # Missing archive evidence stays missing and cannot be promoted.
                source_id = digest([project, key])
                archived = self.runtime.db.execute("SELECT payload FROM events WHERE project=? AND conversation=? "
                    "AND type='UserPromptSubmit' AND id=? AND outcome!='invalidated'",
                    (project, conversation, source_id)).fetchone()
                if archived and digest(json.loads(archived[0]).get("prompt")) == digest(text):
                    return source_id
                return None
            if public_coverage.get("source") == "antigravity_transcript":
                key = ["antigravity-public-prompt-step", conversation, epoch, generation,
                       public_coverage["step_index"], digest(text)]
            payload = {"prompt": text, "source": "antigravity_public_hook",
                       "capture_coverage": observed["capture_coverage"],
                       "host_epoch": epoch}
            task = self.runtime.task(project, conversation)
            item, fresh = self.runtime._event(project, conversation, "UserPromptSubmit", payload,
                event_id=key, task_id=task["id"] if task else None,
                task_revision=task["revision"] if task else None,
                task_write_version=task["write_version"] if task else None,
                execution_epoch=task["execution_epoch"] if task else None,
                outcome="reported" if observed_public("UserPromptSubmit", payload) else "unknown")
            if fresh:
                self.runtime._work_capture_safely(project, item["id"], str(self.workspace),
                                                 raw=payload, conversation=conversation)
            # Repeated invocations and legacy IDs still refer to this exact
            # user statement; exclude its indexed record and public segments.
            return item["id"]

    def _stop_transcript_public(self, project, conversation, observed, raw, epoch, generation, phase_guard):
        """Recover only a new terminal Stop from a newly verified public window.

        App 2.23's Stop contract supplies execution state and transcriptPath,
        not finalModelOutput. A matched Post remains partial evidence: this
        routine re-reads the public file and proves its terminal boundary.
        """
        if ("finalModelOutput" in raw or not observed["fullyIdle"] or observed["error"]
                or observed["terminationReason"] not in {"model_stop", "NO_TOOL_CALL"}
                or observed["capture_coverage"].get("workspace_association") != "installed_workspace"
                or observed["capture_coverage"].get("trajectory_identity") != "current"):
            return None

        def unavailable(reason):
            observed["delivery_recovery_reason"] = reason
            return None

        r = self.runtime
        with r.transaction():
            phase_guard()
            trajectory = r.db.execute("SELECT last_invocation,last_steps FROM antigravity_trajectories "
                "WHERE project=? AND conversation=?", (project, conversation)).fetchone()
            if not trajectory or min(trajectory) < 0:
                return unavailable("stop_window_unbound")
            invocation, initial = tuple(trajectory)
            keys = {kind: digest([epoch, generation, _native_digest({"kind": kind,
                "invocationNum": invocation, "initialNumSteps": initial})])
                for kind in ("PreInvocation", "PostInvocation")}
            window_id = digest([project, ["antigravity-public-window", conversation, keys["PreInvocation"]]])
            post_id = digest([project, ["antigravity-public-response", conversation, keys["PostInvocation"]]])
            input_id = digest([project, ["antigravity-public-input", conversation, keys["PreInvocation"]]])
            def event_payload(identity, kind):
                row = r.db.execute("SELECT payload FROM events WHERE project=? AND conversation=? AND id=? AND type=? "
                                   "AND outcome!='invalidated'",
                                   (project, conversation, identity, kind)).fetchone()
                return row[0] if row else None
            window_raw = event_payload(window_id, "AntigravityPublicWindow")
            post_raw = event_payload(post_id, "AntigravityPublicResponse")
            input_raw = event_payload(input_id, "AntigravityPublicInput")
            if not window_raw or not post_raw or not input_raw:
                return unavailable("stop_window_unbound")
            window, post, public_input = map(json.loads, (window_raw, post_raw, input_raw))
            if window.get("version") != 2 or "prior_stop_event" not in window:
                return unavailable("stop_window_unbound")
            if (window.get("execution_user_step") != window.get("user_step")
                    or window.get("execution_user_digest") != window.get("user_digest")
                    or window.get("expected_execution_num") is not None
                    and window["expected_execution_num"] != observed["executionNum"]):
                return unavailable("stop_boundary_changed")
            post_field = post.get("capture_coverage", {}).get("finalModelOutput", {})
            input_field = public_input.get("capture_coverage", {}).get("lastUserInput", {})
            archive_digest = window.get("native_user_digest", window.get("user_digest"))
            if (not post.get("public_response_digest") or post_field.get("available") is not True
                    or post_field.get("truncated") is not False
                    or post_field.get("full_original_available") is not True):
                return unavailable("stop_public_response_unverified")
            if (public_input.get("public_input_digest") != archive_digest
                    or ("native_user_digest" in window and input_field.get("source") != "native_hook"
                        and input_field.get("native_match_verified") is not True)
                    or input_field.get("available") is not True or input_field.get("truncated") is not False
                    or input_field.get("full_original_available") is not True):
                return unavailable("stop_input_unverified")
            # The prompt archive must match the exact source selected by Pre,
            # including the native-stop boundary used by prompt deduplication.
            if input_field.get("source") == "antigravity_transcript" and "native_user_digest" not in window:
                source_keys = [["antigravity-public-prompt-step", conversation, epoch, generation,
                                window["user_step"], window["user_digest"]]]
            else:
                legacy = ["antigravity-public-prompt", epoch, generation,
                          window.get("prompt_stop_event", window["prior_stop_event"]), archive_digest]
                source_keys = [[legacy[0], conversation, *legacy[1:]], legacy]
            for key in source_keys:
                archive_id = digest([project, key])
                payload = event_payload(archive_id, "UserPromptSubmit")
                if payload and digest(json.loads(payload).get("prompt")) == archive_digest:
                    break
            else:
                return unavailable("stop_input_unverified")

            def boundary():
                current = r.db.execute("SELECT generation,last_invocation,last_steps,ambiguous FROM antigravity_trajectories "
                    "WHERE project=? AND conversation=?", (project, conversation)).fetchone()
                prior = r.db.execute("SELECT id FROM events WHERE project=? AND conversation=? AND type='AntigravityStop' "
                    "ORDER BY created DESC,id DESC LIMIT 1", (project, conversation)).fetchone()
                if (not current or tuple(current) != (generation, invocation, initial, 0)
                        or (prior[0] if prior else None) != window["prior_stop_event"]
                        or self._task_signature(project, conversation) != window.get("task_signature")
                        or event_payload(input_id, "AntigravityPublicInput") != input_raw
                        or event_payload(window_id, "AntigravityPublicWindow") != window_raw
                        or event_payload(archive_id, "UserPromptSubmit") != payload
                        or event_payload(post_id, "AntigravityPublicResponse") != post_raw):
                    return "stop_boundary_changed"
                for kind, key in keys.items():
                    receipt = r.db.execute("SELECT state,host_epoch,generation,task_signature FROM antigravity_receipts "
                        "WHERE project=? AND conversation=? AND event_key=? AND kind=?",
                        (project, conversation, key, kind)).fetchone()
                    expected = window["pre_receipt_signature"] if kind == "PreInvocation" else window["task_signature"]
                    if not receipt or tuple(receipt) != ("complete", epoch, generation, expected):
                        return "stop_boundary_changed"
                return None
            reason = boundary()
            if reason:
                return unavailable(reason)

        from .antigravity_transcript import _regular_path, read_public
        path, _ = _regular_path(raw)
        if path is None:
            return unavailable("stop_transcript_unavailable")
        def file_version():
            current, _ = _regular_path(raw)
            if current != path:
                return None
            try:
                info = current.stat(follow_symlinks=False)
                return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns
            except OSError:
                return None
        version = file_version()
        snapshot = read_public(raw)
        if not snapshot.get("available"):
            return unavailable("stop_transcript_unavailable")
        if version is None or file_version() != version:
            return unavailable("stop_transcript_changed")
        response = {"kind": "PostInvocation", "invocationNum": invocation,
                    "initialNumSteps": initial, "capture_coverage": {}}
        self._transcript_public(project, conversation, response, raw, epoch, generation, phase_guard,
                                _snapshot=snapshot)
        text = response.get("finalModelOutput")
        field = response["capture_coverage"].get("finalModelOutput", {})
        if (not isinstance(text, str) or not text.strip() or field.get("truncated") is not False
                or field.get("full_original_available") is not True
                or digest(text) != post["public_response_digest"]
                or field.get("step_index") != post_field.get("step_index")):
            return unavailable("stop_public_response_unverified")
        response_step = field["step_index"]
        if any(item["step_index"] >= initial and item["step_index"] != response_step
               and (item["type"], item["source"], item["status"]) != ("EPHEMERAL_MESSAGE", "SYSTEM_SDK", "DONE")
               for item in snapshot["records"]):
            return unavailable("stop_transcript_not_terminal")

        def commit_guard():
            reason = boundary()
            if reason:
                return reason
            return None if file_version() == version else "stop_transcript_changed"
        observed["finalModelOutput"] = text
        observed["proven_public_response_event"] = post_id
        observed["capture_coverage"]["finalModelOutput"] = {
            **field, "execution_completion": "verified_native_stop"}
        observed["delivery_recovery_reason"] = "stop_public_output_recovered"
        return commit_guard

    def _awaiting_phase(self, project, conversation, task):
        if not task or task["status"] != "delivered":
            return None
        r = self.runtime
        from .phase_review import scope
        host_scope = scope(r, project)
        if host_scope is None:
            return None
        return r.db.execute("SELECT id,start_time FROM review_phases WHERE project=? AND host_scope=? AND conversation=? "
            "AND task_id=? AND task_revision=? AND delivery_version=? AND state='awaiting_stop' "
            "AND session_epoch=? AND governance_epoch=?", (project, host_scope, conversation, task["id"],
            task["revision"], task["write_version"], r.session_epoch(), r.host_epoch())).fetchone()

    def _pending_stop_proof(self, project, conversation, observed):
        text = _complete_stop_text(observed)
        if text is None:
            return {}
        r = self.runtime
        phase = self._awaiting_phase(project, conversation, r.task(project, conversation))
        return {"phase_stop": [phase["id"], r.host_epoch(), digest(text)]} if phase else {}

    def _stop(self, project, conversation, observed, event_key, phase_guard, delivery_guard=None, *, recover=False):
        r = self.runtime
        with r.transaction(event_write=True):
            current = r.db.execute("SELECT rowid,* FROM antigravity_receipts WHERE project=? AND conversation=? AND event_key=?",
                                   (project, conversation, event_key)).fetchone()
            if current is None:
                raise ContractError("context_changed: native stop receipt unavailable")
            if current["state"] == "complete":
                return json.loads(current["output"]), current["task_signature"], None
            phase_guard()
            if recover and self._pending_stop_recovery_reason(project, conversation, observed, event_key, current,
                    current["host_epoch"], current["generation"]) is not None:
                return {"decision": "stop"}, None, None
            exact = recover and _stop_receipt_proof(current) is not None
            output, signature, staged = self._stop_locked(project, conversation, observed, event_key, current,
                                                           delivery_guard, stage=not recover or exact)
            r.db.execute("UPDATE antigravity_receipts SET state='complete',output=?,task_signature=? "
                         "WHERE project=? AND conversation=? AND event_key=?",
                         (encode(output), signature, project, conversation, event_key))
            if recover and not exact:
                r._metric(project, "antigravity_stop_collision_recovered")
            return output, signature, staged

    def _stop_locked(self, project, conversation, observed, event_key, receipt, delivery_guard=None, *, stage):
        """调用者持写事务；旧碰撞恢复须与完成回执原子提交。"""
        if delivery_guard:
            reason = delivery_guard()
            if reason:
                observed.pop("finalModelOutput", None)
                observed.pop("proven_public_response_event", None)
                observed["capture_coverage"]["finalModelOutput"] = {"available": False,
                    "full_original_available": False, "truncated": False, "source": "antigravity_transcript"}
                observed["delivery_recovery_reason"] = reason
        r = self.runtime
        task = r.task(project, conversation)
        phase = self._awaiting_phase(project, conversation, task) if _complete_stop_text(observed) is not None else None
        earlier_pending = phase and r.db.execute("SELECT 1 FROM antigravity_receipts WHERE project=? AND conversation=? "
            "AND kind='Stop' AND state='pending' AND host_epoch=? AND generation=? "
            "AND created>=? AND created<=? AND (created<? OR rowid<?) "
            "AND json_extract(CASE WHEN json_valid(output) THEN output END,'$.phase_stop[0]')=? "
            "AND json_extract(CASE WHEN json_valid(output) THEN output END,'$.phase_stop[1]')=? LIMIT 1", (project, conversation,
            receipt["host_epoch"], receipt["generation"], phase["start_time"],
            receipt["created"], receipt["created"], receipt["rowid"], phase["id"], r.host_epoch())).fetchone()
        if earlier_pending:
            # Preserve the new observation, but it cannot close an older delivery.
            observed["delivery_recovery_reason"] = "earlier_stage_stop_pending"
        event, fresh = r._event(project, conversation, "AntigravityStop", observed,
                            event_id=["antigravity", conversation, event_key],
                            task_id=task["id"] if task else None,
                            task_revision=task["revision"] if task else None)
        if fresh and observed["fullyIdle"] and not earlier_pending:
            r._execution_fence(project, conversation, "antigravity_execution_stopped")
        staged = None
        if fresh:
            from .antigravity_stop_diagnostics import record, result
            text = observed.get("finalModelOutput")
            complete = not earlier_pending and (_complete_stop_text(observed) is not None if text else _terminal_stop(observed))
            stop_result = result(observed, complete)
            # 原生终止事实与公开说明分别留证。停止不等于任务交付，部分输出
            # 仍可作为 reported 工作记录，但不能触发交付案例或AI阶段摘要。
            if isinstance(text, str) and text.strip():
                payload = {"last_assistant_message": text, "source": "antigravity_public_hook",
                           "completion": "complete" if complete else "partial",
                           "termination_reason": observed["terminationReason"],
                           "capture_coverage": observed["capture_coverage"],
                           "host_epoch": self._epoch()}
                if observed.get("delivery_recovery_reason") == "stop_public_output_recovered":
                    payload["proven_public_response_event"] = observed["proven_public_response_event"]
                public, public_fresh = self.runtime._event(project, conversation, "Stop", payload,
                    event_id=["antigravity-public-stop", conversation, event_key],
                    task_id=task["id"] if task else None,
                    task_revision=task["revision"] if task else None,
                    task_write_version=task["write_version"] if task else None,
                    execution_epoch=task["execution_epoch"] if task else None,
                    outcome="reported" if observed_public("Stop", payload) else "unknown")
                record(self.runtime, project, event["id"], public["id"], stop_result)
                if public_fresh:
                    if stage and complete and phase and r.config["scheduler"]["enabled"] and r._register_stop_requests(
                            project, public["id"], str(self.workspace), conversation, payload):
                        staged = (task, public, payload)
                    else:
                        if complete:
                            r._capture_delivery(project, conversation, task, public, payload)
                        r._work_capture_safely(project, public["id"], str(self.workspace), raw=payload,
                                               summarize=complete, conversation=conversation)
            else:
                record(self.runtime, project, event["id"], None, stop_result)
                self.runtime._work_capture_safely(project, event["id"], str(self.workspace), raw=observed,
                                                  summarize=complete, conversation=conversation)
        # 后置签名也必须在相同快照内取得，不能接纳提交后出现的新任务。
        return {"decision": "stop"}, self._task_signature(project, conversation), staged

    def _pending_stop_recovery_reason(self, project, conversation, observed, event_key, old, epoch, generation):
        """Recover an exact staged delivery or a proven legacy ID collision."""
        r = self.runtime
        if old["state"] != "pending" or old["kind"] != "Stop":
            return "receipt_not_pending_stop"
        if old["host_epoch"] != epoch or old["generation"] != generation:
            return "receipt_boundary_changed"
        if old["task_signature"] != self._task_signature(project, conversation):
            return "receipt_task_changed"
        native_digest = _native_digest(observed)
        if native_digest != old["raw_digest"]:
            return "receipt_native_identity_changed"
        proof = _stop_receipt_proof(old)
        if proof is not None:
            if self._pending_stop_proof(project, conversation, observed).get("phase_stop") != proof:
                return "receipt_public_evidence_changed"
        else:
            legacy_id = digest([project, ["antigravity", event_key]])
            collision = r.db.execute("SELECT conversation,type,payload FROM events WHERE id=?", (legacy_id,)).fetchone()
            if not collision or collision["conversation"] == conversation or collision["type"] != "AntigravityStop":
                return "legacy_cross_conversation_collision_unproven"
            recorded = json.loads(collision["payload"])
            if not isinstance(recorded, dict) or _native_digest(recorded) != old["raw_digest"]:
                return "legacy_native_identity_mismatch"
        # 新／旧原生与公开 Stop 任一已经落地都不能重放。即使出现不完整
        # 数据或关联投影，也不能仅凭另一会话占用旧 ID 推断副作用未发生。
        ids = [digest([project, value]) for value in (
            ["antigravity", conversation, event_key],
            ["antigravity-public-stop", conversation, event_key],
            ["antigravity-public-stop", event_key])]
        if r.db.execute("SELECT 1 FROM events WHERE conversation=? AND id IN (?,?,?) LIMIT 1",
                        (conversation, *ids)).fetchone():
            return "stop_effect_already_recorded"
        if r.db.execute("SELECT 1 FROM events WHERE project=? AND conversation=? AND created>=? LIMIT 1",
                        (project, conversation, old["created"])).fetchone():
            return "later_conversation_effects_present"
        if r.db.execute("SELECT 1 FROM work_memories WHERE project=? AND conversation=? AND created>=? LIMIT 1",
                        (project, conversation, old["created"])).fetchone():
            return "later_work_projection_present"
        if r.db.execute("SELECT 1 FROM delivery_rounds d JOIN task_states t ON t.project=d.project "
                        "AND t.id=d.task_id AND t.revision=d.revision AND t.write_version=d.write_version "
                        "WHERE d.project=? AND t.conversation=? AND d.created>=? LIMIT 1",
                        (project, conversation, old["created"])).fetchone():
            return "later_delivery_present"
        if r.db.execute("SELECT 1 FROM review_phases WHERE project=? AND conversation=? AND event_id IN (?,?,?) LIMIT 1",
                        (project, conversation, *ids)).fetchone():
            return "phase_effect_already_recorded"
        return None

    def _finish_staged_stop(self, project, conversation, staged, governance_epoch, phase_guard):
        r = self.runtime
        from .scheduler_wakeup import pending
        task, event, payload = staged
        wake = None
        try:
            wake = pending(r, project)
        except (ValueError, TypeError, sqlite3.Error):
            pass
        early = wake is not None and wake["event_id"] == event["id"]
        if early:
            r._dispatch_scheduler_wake(project, str(self.workspace), event_id=event["id"],
                                       expected_epoch=governance_epoch, _phase_guard=phase_guard)
        try:
            with r.transaction():
                r.assert_host_epoch(governance_epoch)
                phase_guard()
                from .review_evidence import available_event_sql
                if r.db.execute("SELECT 1 FROM events e WHERE project=? AND id=? AND " + available_event_sql("e"),
                                (project, event["id"])).fetchone():
                    r._capture_delivery(project, conversation, task, event, payload)
                    r._work_capture_safely(project, event["id"], str(self.workspace), raw=payload, summarize=True,
                                           conversation=conversation, stop_requests_recorded=True)
        except (OSError, ValueError, TypeError, sqlite3.Error):
            pass  # The original Stop and its seal request have already committed.
        if not early:
            self._schedule(project, governance_epoch, phase_guard)

    def _schedule(self, project, governance_epoch, phase_guard):
        r, token = self.runtime, None
        try:
            if r.config["scheduler"]["enabled"]:
                if r.scheduler_wake(project, expected_epoch=governance_epoch, _phase_guard=phase_guard):
                    token = r.claim_scheduler_worker(expected_epoch=governance_epoch, _phase_guard=phase_guard)
                    if token:
                        r._launch_scheduler(str(self.workspace), token)
            elif r.admin_policy(project)["enabled"]:
                from .admin import _settings
                from .admin_queue import claim_dispatch
                _settings(r.admin_effective_config(project))
                token = claim_dispatch(r, project, expected_epoch=governance_epoch, _phase_guard=phase_guard)
                if token:
                    r._launch_admin(str(self.workspace), token)
        except (OSError, ValueError, TypeError, sqlite3.Error):
            if token:
                try:
                    if r.config["scheduler"]["enabled"]:
                        r.release_scheduler_worker(token)
                    else:
                        from .admin_queue import release_dispatch
                        release_dispatch(r, project, token)
                except sqlite3.Error:
                    pass
            r._metric(project, "antigravity_schedule_failed")

    def handle(self, event, raw):
        if event not in EVENTS:
            raise ContractError("antigravity_unsupported_event")
        if event == "PreToolUse" and self.mode != "enforce":
            # observe 安装不接前置守卫；防止调用该入口暗中取得任务绑定。
            return {}
        with hook_writes(self.runtime, event):
            return self._handle(event, raw)

    def _handle(self, event, raw):
        project, conversation, mounted = self._common(raw)
        observed = self._observable(event, raw)
        if event in {"PreInvocation", "PostInvocation", "Stop"}:
            observed["capture_coverage"]["workspace_association"] = (
                "installed_workspace" if len(mounted) == 1 else "unknown_multi_workspace")
            if len(mounted) != 1:
                observed.pop("lastUserInput", None)
                observed.pop("finalModelOutput", None)
        # 诊断元数据不是事件身份；仅持久化不可逆摘要，正文仍经 clean。
        # 可选公开字段是捕获能力，不改变已存在的原生事件身份。升级或更换
        # modelName不能重放同一次Stop的fence/交付，也不回补旧回执的副作用。
        raw_digest = _native_digest(observed)
        r = self.runtime
        replayed_stop = False
        recover_stop = False
        with r.transaction(event_write=True):
            r.bind_session(project, conversation)
            epoch = self._epoch()
            # 在缓存查找前处理计数回退，旧 PreInvocation 不能绕过轨迹失效。
            trajectory = self._trajectory(project, conversation, observed)
            if trajectory["ambiguous"] and event == "PreInvocation":
                # Also invalidate handles issued by older releases before a
                # replay or an account boundary can short-circuit this call.
                r.db.execute("DELETE FROM context_access WHERE project=? AND conversation=?", (project, conversation))
            if event in {"PreInvocation", "PostInvocation", "Stop"}:
                observed["capture_coverage"]["trajectory_identity"] = (
                    "ambiguous" if trajectory["ambiguous"] else "current")
                if trajectory["ambiguous"]:
                    observed.pop("lastUserInput", None)
                    observed.pop("finalModelOutput", None)
            # 0.14.0 的摘要先脱敏，无法可靠恢复原输入或忽略旧 modelName。
            # 同一代旧回执需要显式重置，不能把升级当作新事件而重放副作用。
            legacy = r.db.execute("SELECT 1 FROM antigravity_receipts WHERE project=? AND conversation=? "
                                  "AND generation>=? AND raw_digest NOT LIKE 'v2:%' LIMIT 1",
                                  (project, conversation, trajectory["reset_generation"])).fetchone()
            if legacy:
                if event == "PreInvocation":
                    return {"injectSteps": [{"ephemeralMessage": "Agent Learning: native event identity was upgraded. "
                        "A trusted antigravity-session-reset is required for this conversation before resuming plugin context."}]}
                return self._deny("native_identity_upgrade_requires_trusted_reset") if event == "PreToolUse" else (
                    {"decision": "stop"} if event == "Stop" else {})
            event_key = digest([epoch, trajectory["generation"], raw_digest])
            old = r.db.execute("SELECT * FROM antigravity_receipts WHERE project=? AND conversation=? AND event_key=?",
                               (project, conversation, event_key)).fetchone()
            prior_boundary = r.db.execute("SELECT host_epoch,generation FROM antigravity_receipts WHERE project=? AND conversation=? AND raw_digest=? "
                                          "ORDER BY created DESC LIMIT 1", (project, conversation, raw_digest)).fetchone()
            if (not old and prior_boundary and (prior_boundary["host_epoch"] != epoch or prior_boundary["generation"] != trajectory["generation"])
                    and trajectory["reset_generation"] <= prior_boundary["generation"]):
                return (self._deny("stale_native_event_requires_trusted_reset") if event == "PreToolUse" else
                        {"decision": "stop"} if event == "Stop" else {})
            if old:
                if old["host_epoch"] != epoch:
                    return (self._deny("stale_native_event") if event == "PreToolUse" else
                            {"decision": "stop"} if event == "Stop" else {})
                if event == "PreToolUse":
                    output = json.loads(old["output"])
                    if output.get("decision") == "deny":
                        return output
                    if old["state"] != "complete" or old["task_signature"] != self._task_signature(project, conversation):
                        return self._deny("native_event_replay_or_task_changed")
                    step = r.db.execute("SELECT closed,conflict FROM antigravity_steps WHERE project=? AND conversation=? "
                                        "AND generation=? AND step_index=?", (project, conversation, old["generation"], observed["stepIdx"])).fetchone()
                    if not step or step["closed"] or step["conflict"]:
                        return self._deny("native_operation_already_terminal_or_conflicted")
                    tool = observed["toolCall"]
                    if tool["name"] not in RECOVERY_TOOLS:
                        verdict = r.check_execution(project, conversation, r.task(project, conversation),
                            {"tool_name": tool["name"], "tool_input": tool["args"], "cwd": str(self.workspace)})
                        if verdict["decision"] == "denied":
                            return self._deny("native_replay_execution_denied: " + verdict["reason"])
                    # 宿主审批仍必须执行；缓存通过不能转换成自动 allow。
                    return {"decision": "ask", "reason": "Agent Learning: execution checks passed; retain host approval."}
                if old["state"] == "complete":
                    if event == "PreInvocation":
                        if trajectory["ambiguous"]:
                            return {}
                        receipt_signature, _, _ = self._receipt_signatures(project, conversation, event)
                        if old["task_signature"] != receipt_signature:
                            return {}
                    if (event == "Stop" and observed["fullyIdle"] and not trajectory["ambiguous"]
                            and old["task_signature"] == self._task_signature(project, conversation)):
                        replayed_stop = True
                    else:
                        return json.loads(old["output"])
                # 不确定前次提交状态时不重投可能已消费通知，也不再次停止fence。
                if not replayed_stop and event in {"PreInvocation", "PostInvocation", "Stop"}:
                    recover_stop = (event == "Stop" and not trajectory["ambiguous"] and
                        self._pending_stop_recovery_reason(project, conversation, observed, event_key,
                                                           old, epoch, trajectory["generation"]) is None)
                    if not recover_stop:
                        return {"decision": "stop"} if event == "Stop" else {}
            receipt_signature, phase_task_signature, history_signature = self._receipt_signatures(project, conversation, event)
            governance_epoch = r.host_epoch()
            if not old:
                proof = self._pending_stop_proof(project, conversation, observed) if event == "Stop" else {}
                r.db.execute("INSERT INTO antigravity_receipts(project,conversation,event_key,kind,host_epoch,generation,"
                             "raw_digest,task_signature,output,created) VALUES(?,?,?,?,?,?,?,?,?,?)", (project, conversation,
                             event_key, event, epoch, trajectory["generation"], raw_digest, receipt_signature, encode(proof), time.time()))
                if event in {"PreInvocation", "Stop"} and not trajectory["ambiguous"]:
                    try:
                        r.admin_observe_model(project, conversation, raw.get("modelName"), expected_epoch=epoch)
                    except ContractError:
                        r._metric(project, "admin_model_observation_rejected")
            operation, conflict, stale = (None, False, False)
            if event in {"PreToolUse", "PostToolUse"}:
                operation, conflict, stale = self._step(project, conversation, observed, trajectory, epoch)

        generation = trajectory["generation"]
        def phase_guard():
            if event == "Stop":
                r.assert_host_epoch(governance_epoch)
            self._assert_phase(project, conversation, epoch, generation, phase_task_signature)

        if replayed_stop:
            # 事件回执与后台派发不是一笔事务。允许失效前的同一阶段重试
            # 幂等派发；队列仍排除活跃/结果未知的模型调用，不重复记录/fence。
            self._schedule(project, governance_epoch, phase_guard)
            return json.loads(old["output"])
        if event in {"PreInvocation", "PostInvocation", "Stop"}:
            observed.update(host_epoch=epoch, generation=generation)
            if event != "Stop" and len(mounted) == 1 and not trajectory["ambiguous"]:
                self._transcript_public(project, conversation, observed, raw,
                                        epoch, generation, phase_guard)
        work_refresh = None
        if event == "PreInvocation":
            self._public_input(project, conversation, observed, event_key, phase_guard)
            if trajectory["ambiguous"]:
                # Retain diagnostic coverage, but never bind a new handle or
                # turn an old pending error into a query on an unknown branch.
                with r.transaction():
                    phase_guard()
                    r.db.execute("UPDATE antigravity_receipts SET state='complete',output='{}' "
                                 "WHERE project=? AND conversation=? AND event_key=?",
                                 (project, conversation, event_key))
                return {}
            source_event_id = self._capture_prompt(
                project, conversation, observed, generation, epoch, phase_guard, mounted)
            access = r.register_context(project, conversation, expected_epoch=epoch, _phase_guard=phase_guard)
            fault = r.db.execute("SELECT signature,query FROM antigravity_faults WHERE project=? AND conversation=? AND host_epoch=? AND state='pending' "
                                 "ORDER BY created LIMIT 1", (project, conversation, epoch)).fetchone()
            public_input = observed["capture_coverage"].get("lastUserInput", {})
            complete_input = (public_input.get("available") is True
                              and public_input.get("truncated") is False
                              and public_input.get("full_original_available") is True)
            # A missing/partial public prompt is still recorded with coverage,
            # but cannot become a new query or inherit an old continuation.
            query = fault["query"] if fault and fault["query"].strip() else (
                observed.get("lastUserInput", "") if complete_input else "")
            if complete_input and query.strip() and not fault and len(mounted) == 1:
                from .antigravity_work_context import AntigravityWorkRefresh
                prompt_scope = observed.get("_history_boundary") or source_event_id or digest(query)
                work_refresh = AntigravityWorkRefresh(r, project, conversation,
                    [epoch, governance_epoch, generation, history_signature, prompt_scope],
                    verified_boundary=observed.get("_verified_user_boundary"))
            outcome = {}
            fault_since = (observed.get("_verified_user_started")
                           if observed.get("_verified_user_repeated") else None)
            text = r._context(project, conversation,
                              query=query, context_handle=access["context_handle"],
                              expected_epoch=epoch, delivery="ephemeral", _phase_guard=phase_guard, _outcome=outcome,
                              workspace=str(self.workspace), raw=raw, _query_available=bool(query.strip()),
                              _source_event_id=source_event_id, _work_refresh=work_refresh,
                              _native_user_started=fault_since,
                              _recall_step=observed.get("_recall_step") if work_refresh else None)
            if fault:
                with r.transaction():
                    phase_guard()
                    pending = outcome.get("retryable") or outcome.get("cooling") or outcome.get("delivery_pending")
                    r.db.execute("UPDATE antigravity_faults SET state=? WHERE project=? AND conversation=? AND signature=?",
                                 ("pending" if pending else "queried", project, conversation, fault["signature"]))
            output = {"injectSteps": [{"ephemeralMessage": text}]} if text else {}
        elif event == "Stop":
            delivery_guard = None if recover_stop else self._stop_transcript_public(
                project, conversation, observed, raw, epoch, generation, phase_guard)
            options = {"recover": True} if recover_stop else {}
            output, phase_task_signature, staged = self._stop(project, conversation, observed, event_key,
                                                             phase_guard, delivery_guard, **options)
            if phase_task_signature is None:
                return output
            if staged is not None:
                self._finish_staged_stop(project, conversation, staged, governance_epoch, phase_guard)
            elif observed["fullyIdle"]:
                self._schedule(project, governance_epoch, phase_guard)
            return output
        elif event == "PostInvocation":
            output = self._public_response(project, conversation, observed, event_key, phase_guard)
        else:
            associated = self._tool_workspace(observed["toolCall"], mounted)
            if not associated or trajectory["ambiguous"] or stale:
                reason = ("workspace_association_unknown" if not associated else
                          "trajectory_identity_ambiguous" if trajectory["ambiguous"] else "stale_native_operation")
                self._record_unassociated(project, conversation, observed, event_key, reason, phase_guard)
                output = self._deny(reason) if event == "PreToolUse" else {}
            else:
                tool = observed["toolCall"]
                if event == "PreToolUse" and "context_handle" in tool["args"]:
                    try:
                        r.access_context(project, tool["args"]["context_handle"], conversation, epoch)
                    except ContractError:
                        output = self._deny("context_handle_native_conversation_mismatch")
                        with r.transaction():
                            phase_guard()
                            r.db.execute("UPDATE antigravity_receipts SET state='complete',output=? WHERE project=? AND conversation=? AND event_key=?",
                                         (encode(output), project, conversation, event_key))
                        return output
                if (event == "PreToolUse" and tool["name"] in {"mcp__agent_learning__" + name for name in ("task_update", "case_feedback", "knowledge_use")}
                        and "context_handle" not in tool["args"]):
                    output = self._deny("context_handle_required_for_native_write")
                    with r.transaction():
                        phase_guard()
                        r.db.execute("UPDATE antigravity_receipts SET state='complete',output=? WHERE project=? AND conversation=? AND event_key=?",
                                     (encode(output), project, conversation, event_key))
                    return output
                normalized = {"hook_event_name": event, "cwd": str(self.workspace), "session_id": conversation,
                              "tool_name": tool["name"], "tool_input": tool["args"], "tool_use_id": operation}
                if event == "PostToolUse":
                    # error 空只证明原生回调完成；没有退出码或后台结果，绝不宣称成功。
                    normalized["tool_response"] = {"isError": bool(observed["error"]), "error": observed["error"]}
                context_outcome = {}
                result = r.handle_hook(normalized, context_delivery=False, expected_epoch=epoch, _phase_guard=phase_guard,
                                       _adapter_event_key=event_key, _adapter_conflict=conflict,
                                       _context_outcome=context_outcome)
                if event == "PreToolUse":
                    denial = result.get("hookSpecificOutput", {})
                    if conflict or denial.get("permissionDecision") == "deny":
                        output = self._deny("native_step_conflict") if conflict else self._deny(denial.get("permissionDecisionReason", "execution_denied"))
                    else:
                        output = {"decision": "ask", "reason": "Agent Learning: execution checks passed; retain host approval."}
                else:
                    if observed["error"] and not context_outcome.get("event_invalidated"):
                        with r.transaction():
                            phase_guard()
                            # observe 的孤儿结果没有工具前置任务绑定。仅把当前任务
                            # 用作查询范围，不更改原事件或案例的 task_id / 证据归属。
                            operation_id = digest([conversation, operation])
                            binding = r.db.execute("SELECT task_id FROM operations WHERE project=? AND id=?", (project, operation_id)).fetchone()
                            if binding and binding["task_id"] is None:
                                self._orphan_fault(project, conversation, epoch, normalized)
                    output = {}
        with r.transaction(event_write=True):
            phase_guard()
            r.db.execute("UPDATE antigravity_receipts SET state='complete',output=? WHERE project=? AND conversation=? AND event_key=?",
                         (encode(output), project, conversation, event_key))
            if work_refresh is not None:
                work_refresh.commit(output)
        if event == "PreInvocation" and len(mounted) == 1 and not trajectory["ambiguous"]:
            # Native invocations do not pass through Runtime's prompt Hook.
            # Recover only a persisted hint in this exact host/account scope;
            # the normal native phase guard still controls the launcher.
            from .scheduler_wakeup import pending
            try:
                wake = pending(r, project)
                if wake is not None and wake["next_try"] <= time.time():
                    self._schedule(project, governance_epoch, phase_guard)
            except (OSError, ValueError, TypeError, sqlite3.Error):
                pass
        if event == "PreInvocation" and r.config["software_updates"]["enabled"]:
            # Keep update prose out of the persisted native replay receipt. A new
            # safe event can deliver a newly cached version; replaying this event
            # repeats only its project knowledge output, never an old update ask.
            warning = r._schedule_software_update(str(self.workspace))
            if warning:
                output = {**output, "injectSteps": [*output.get("injectSteps", []), {"ephemeralMessage": warning}]}
            output = r._attach_software_update_notice(output, host="antigravity")
        return output


Adapter = AntigravityAdapter
