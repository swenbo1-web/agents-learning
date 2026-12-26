#!/usr/bin/env python3
"""接收官方 Codex Hook JSON，记录与上下文处理统一交给 runtime。"""

from __future__ import annotations

import codecs
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
from typing import Any


MAX_INPUT_BYTES = 2 * 1024 * 1024
# Codex embeds the full image in a view_image result. Only its wire size
# receives extra room. The event passed to Runtime still has the usual limit.
MAX_IMAGE_INPUT_BYTES = 16 * 1024 * 1024
MAX_THREAD_INPUT_BYTES = 16 * 1024 * 1024
_THREAD_CHUNK = 128 * 1024
_THREAD_TEXT = re.compile(
    rb'"tool_response"\s*:\s*\{\s*(?:"isError"\s*:\s*(?:true|false)\s*,\s*)?'
    rb'"content"\s*:\s*\[\s*\{\s*(?:"type"\s*:\s*"text"\s*,\s*)?"text"\s*:\s*"')
_IMAGE_REF_BYTES = len("sha256:") + 2 * hashlib.sha256().digest_size
_IMAGE_HEADER = re.compile(
    rb'"image_url"\s*:\s*"(data:(?:application/octet-stream|image/(?:png|jpeg|jpg|webp|gif|bmp));base64,)')
_BASE64 = re.compile(rb"[a-zA-Z0-9+/]+={0,2}")
EVENTS = {"SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "Stop",
          "Interrupt", "SubagentStart", "SubagentStop"}
MODES = {"observe", "enforce"}
FAILURES = {
    "arguments_invalid": "the installed hook arguments are invalid.",
    "input_too_large": "hook input exceeded the limit; this event was not recorded.",
    "input_invalid": "hook input was invalid; this event was not recorded.",
    "event_mismatch": "the event did not match the installed hook entry; this event was not recorded.",
    "release_unverified": "the installed runtime release could not be verified.",
    "release_changed": "this hook belongs to another release. Review the updated hooks and reload the project connection. 本次未采集，请审阅新版 Hook 并重载项目连接。",
    "runtime_unavailable": "runtime processing failed; event persistence and policy could not be confirmed.",
    "worktree_binding_pending": "the earlier worktree session could not switch to the shared project at this boundary.",
    "response_invalid": "runtime returned an invalid response; its result could not be confirmed.",
}


def _emit(output: dict[str, Any]) -> None:
    # ASCII 转义让 Windows 的终端编码不会影响 Hook 的 UTF-8 JSON 协议。
    sys.stdout.write(json.dumps(output, ensure_ascii=True, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def _runtime_reason(exc: Exception) -> str:
    if isinstance(exc, sqlite3.Error):
        from agent_learning.sqlite_policy import is_busy_error
        return "database_busy" if is_busy_error(exc) else "storage_error"
    if isinstance(exc, OSError):
        return "io_error"
    if isinstance(exc, (TypeError, ValueError)):
        return "invalid_state"
    return "unexpected_error"


def _failure(kind: str | None, mode: str | None, code: str, *, diagnostic: str = "") -> None:
    # 只输出固定分类；原始输入、路径和异常可能带凭据，不能进入宿主反馈。
    message = "Agent Learning [" + code + "]: " + FAILURES[code]
    if diagnostic:
        message += f" ({kind}/{diagnostic})"
    if kind == "Interrupt" and diagnostic == "handle_hook/database_busy":
        message += " 数据库忙，未确认任务暂停。继续前请先用 session_context 核对当前任务状态。"
    if kind == "PreToolUse" and mode == "enforce":
        _emit({"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "deny",
            "permissionDecisionReason": message + " The configured execution guard could not verify this call.",
        }})
    else:
        if mode is None:
            message += " Protection mode is unknown; execution policy was not confirmed."
        _emit({"systemMessage": message})


def _arguments(arguments: list[str]) -> tuple[str | None, str | None, bool]:
    """固定事件名来自安装命令，坏 JSON 不能改变其 PreToolUse 故障策略。"""
    values: dict[str, str] = {}
    invalid = False
    index = 0
    while index < len(arguments):
        flag = arguments[index]
        if flag not in {"--event", "--hook-mode"} or index + 1 >= len(arguments):
            invalid = True
            break
        value = arguments[index + 1]
        allowed = EVENTS if flag == "--event" else MODES
        if value not in allowed or flag in values:
            invalid = True
        else:
            values[flag] = value
        index += 2
    return values.get("--event"), values.get("--hook-mode"), invalid


def _mode(explicit: str | None) -> str | None:
    if explicit is not None:
        return explicit
    environment = os.environ.get("ALP_HOOK_MODE")
    if environment is not None:
        return environment if environment in MODES else None
    # 不创建目录、不导入待验证代码。只读取能够确认的策略开关；坏配置不猜默认值。
    try:
        default_home = (Path(os.environ["LOCALAPPDATA"]) / "AgentLearning"
                        if os.environ.get("LOCALAPPDATA") else Path.home() / ".local/share/agent-learning")
        home = Path(os.environ.get("ALP_HOME") or default_home).resolve()
        config_path = Path(os.environ.get("ALP_CONFIG", home / "config.json"))
        supplied = json.loads(config_path.read_text(encoding="utf-8-sig")) if config_path.is_file() else {}
        if not isinstance(supplied, dict):
            return None
        enabled = supplied.get("enforce_task_policy", False)
        return ("enforce" if enabled else "observe") if isinstance(enabled, bool) else None
    except (UnicodeError, ValueError, OSError, RecursionError):
        return None


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate key")
    return obj


def _thread_digest(raw: bytes, pos: int) -> tuple[bytes, str, int]:
    """Consume just the JSON string, retaining a bounded suffix, digest and UTF-8 size."""
    decoder = json.JSONDecoder()
    digest = hashlib.sha256()
    size = 0
    received = len(raw)

    def read_more(limit):
        nonlocal received
        extra = sys.stdin.buffer.read(min(limit, MAX_THREAD_INPUT_BYTES + 1 - received))
        received += len(extra)
        if received > MAX_THREAD_INPUT_BYTES:
            raise OverflowError
        return extra

    if received > MAX_THREAD_INPUT_BYTES:
        raise OverflowError
    while True:
        if len(raw) - pos < _THREAD_CHUNK:
            raw = raw[pos:] + read_more(_THREAD_CHUNK)
            pos = 0
        # Leave an incomplete UTF-8 sequence for the next block. A synthetic
        # closing quote lets the JSON decoder stop at the real one if present.
        chunk, _ = codecs.utf_8_decode(raw[pos:pos + _THREAD_CHUNK], "strict", False)
        for _ in range(12):  # longest JSON escape pair is \uXXXX\uXXXX
            try:
                text, end = decoder.raw_decode('"' + chunk + '"')
                data = text.encode("utf-8")
                break
            except ValueError:
                # Never skip malformed bytes. Retry only at the boundary and
                # reprocess the whole unfinished escape in the next block.
                chunk = chunk[:-1]
        else:
            raise ValueError("invalid thread text")
        digest.update(data)
        size += len(data)
        if end < len(chunk) + 2:
            suffix = raw[pos + len(chunk[:end - 2].encode("utf-8")) + 1:]
            if len(suffix) > MAX_INPUT_BYTES:
                raise OverflowError
            suffix += read_more(MAX_INPUT_BYTES + 1 - len(suffix))
            return suffix, digest.hexdigest(), size
        if not chunk:
            break
        pos += len(chunk.encode("utf-8"))
    raise ValueError("unterminated thread text")


def _large_thread_post(raw: bytes, start: int) -> dict[str, Any]:
    """Only one MCP text string may exceed the envelope cap. Never ingest its transcript."""
    suffix, fingerprint, size = _thread_digest(raw, start + 1)
    marker = os.urandom(16).hex()
    if start + len(suffix) + len(marker) + 2 > MAX_INPUT_BYTES:
        raise OverflowError
    envelope = raw[:start] + b'"' + marker.encode("ascii") + b'"' + suffix
    event = json.loads(envelope.decode("utf-8-sig"), object_pairs_hook=_unique_object)
    if (not isinstance(event, dict) or event.get("hook_event_name") != "PostToolUse"
            or event.get("tool_name") != "mcp__codex_app__read_thread"):
        raise OverflowError
    response = event.get("tool_response")
    if (not isinstance(response, dict) or response.keys() != {"content", "isError"}
            or not isinstance(response["isError"], bool)
            or response["content"] != [{"type": "text", "text": marker}]):
        raise OverflowError
    event["tool_response"] = {"isError": response["isError"], "omitted_thread_text": {
        "sha256": fingerprint, "bytes": size}}
    event["truncated"] = True
    if len(json.dumps(event, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")) > MAX_INPUT_BYTES:
        raise OverflowError
    return event


def _read_event(kind: str | None) -> Any:
    raw = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
    marker = None
    if len(raw) > MAX_INPUT_BYTES:
        if kind != "PostToolUse":
            raise OverflowError
        header = _IMAGE_HEADER.search(raw)
        if not header:
            thread = _THREAD_TEXT.search(raw)
            if thread:
                return _large_thread_post(raw, thread.end() - 1)
            raise OverflowError
        raw += sys.stdin.buffer.read(MAX_IMAGE_INPUT_BYTES + 1 - len(raw))
        start = header.end()
        end = raw.find(b'"', start)
        # Verify a single bounded, unescaped payload before parsing JSON.
        # A small image beside a large arbitrary object must not expand the cap.
        if (len(raw) > MAX_IMAGE_INPUT_BYTES or end <= start or (end - start) % 4
                or len(raw) - (end - header.start(1)) + _IMAGE_REF_BYTES > MAX_INPUT_BYTES
                or not _BASE64.fullmatch(raw, start, end)):
            raise OverflowError
        # Only parse a small JSON envelope, even for non-ASCII filenames.
        # A private placeholder proves the exact field removed was the image.
        marker = os.urandom(16).hex()
        fingerprint = hashlib.sha256(memoryview(raw)[header.start(1):end]).hexdigest()
        raw = raw[:header.start(1)] + marker.encode("ascii") + raw[end:]

    event = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique_object if marker else None)
    if (isinstance(event, dict) and event.get("hook_event_name") == "PostToolUse"
            and event.get("tool_name") == "view_image"):
        parts = event.get("tool_response")
        if isinstance(parts, list) and (not marker or len(parts) == 1):
            remaining = MAX_INPUT_BYTES - len(raw)
            for part in parts:
                if not isinstance(part, dict) or part.get("type") != "input_image":
                    continue
                url = part.get("image_url")
                if marker and url == marker:
                    part["image_url"] = "sha256:" + fingerprint
                    return event
                if not marker and isinstance(url, str) and url.startswith("data:"):
                    data = url.encode("utf-8")
                    remaining += len(data) - _IMAGE_REF_BYTES
                    part["image_url"] = "sha256:" + hashlib.sha256(data).hexdigest()
            if remaining < 0:
                raise OverflowError
    if marker:
        raise OverflowError
    return event


def _release_failure(workspace, plugin_root):
    """Diagnose a stale entry without executing, trusting or forwarding to another release."""
    try:
        from agent_learning.install_update import validate_previous_release
        from agent_learning.project_admission import require_project_installation
        from agent_learning.release import validate_entry

        running = validate_entry(__file__)
        current = require_project_installation(workspace, host="codex")
        target = Path(current["runtime_directory"])
        if (running and target != plugin_root and running["release_id"] != current["release_id"]
                and validate_previous_release(target)["release_id"] == current["release_id"]):
            return "release_changed"
    except Exception:
        pass  # Only two independently verified identities qualify.
    return "release_unverified"


def main(arguments: list[str] | None = None) -> int:
    kind, explicit_mode, invalid_arguments = _arguments(sys.argv[1:] if arguments is None else arguments)
    environment_mode = os.environ.get("ALP_HOOK_MODE")
    mode = explicit_mode or (environment_mode if environment_mode in MODES else None)
    if explicit_mode is None and environment_mode is not None and environment_mode not in MODES:
        invalid_arguments = True
    if invalid_arguments:
        _failure(kind, mode, "arguments_invalid")
        return 0
    if os.environ.get("ALP_DISABLED") == "1":
        _emit({})
        return 0

    try:
        event = _read_event(kind)
        if not isinstance(event, dict):
            _failure(kind, mode, "input_invalid")
            return 0
    except OverflowError:
        _failure(kind, mode, "input_too_large")
        return 0
    except (UnicodeError, ValueError, OSError, RecursionError):
        _failure(kind, mode, "input_invalid")
        return 0

    actual_kind = event.get("hook_event_name")
    if kind is not None and actual_kind != kind:
        _failure(kind, mode, "event_mismatch")
        return 0
    if kind is None:
        kind = actual_kind if isinstance(actual_kind, str) and actual_kind in EVENTS else None
    if kind is None or any(not isinstance(event.get(field), str) or not event[field].strip()
                           for field in ("session_id", "cwd")):
        _failure(kind, mode, "input_invalid")
        return 0

    # 从脚本所属安装副本导入，避免依赖工作目录或另一个插件副本。
    plugin_root = Path(__file__).resolve().parent.parent
    sys.path.insert(0, str(plugin_root))
    fixed = False
    try:
        from agent_learning.project_admission import require_project_installation

        fixed = ((plugin_root / "release.json").exists()
                 or re.fullmatch(r"\d+\.\d+\.\d+-[0-9a-f]{64}", plugin_root.name))
        if os.name == "nt":
            from agent_learning.git_worktrees import codex_hook_checkout
            physical = codex_hook_checkout(event["cwd"])
            if physical is not None:
                event["cwd"] = str(physical)
        binding = require_project_installation(event["cwd"], host="codex",
                                               runtime_directory=plugin_root if fixed else None)
    except Exception as exc:
        if str(exc) == "project_not_installed":
            _emit({})
        else:
            code = (_release_failure(event["cwd"], plugin_root)
                    if fixed and str(exc) == "project_installation_invalid" else "release_unverified")
            _failure(kind, _mode(explicit_mode), code)
        return 0
    mode = _mode(explicit_mode)
    required_mode = binding.get("rollout", {}).get("hook_mode")
    if required_mode and required_mode != (explicit_mode or environment_mode):
        # A shared launcher must not drop either side's enforcement during overlap.
        _failure(kind, "enforce" if "enforce" in (mode, required_mode) else mode, "release_unverified")
        return 0
    try:
        from agent_learning.release import validate_entry

        validate_entry(__file__)
    except Exception:
        _failure(kind, mode, "release_unverified")
        return 0
    stage = "open_runtime"
    try:
        from agent_learning.runtime import Runtime
        from agent_learning.sqlite_policy import hook_writes

        # 持久目录由 Runtime 的 ALP_HOME/平台默认值统一决定。
        # PLUGIN_DATA 不参与选择，避免不同安装副本分裂记录。
        if "checkout" in binding:
            from agent_learning.codex_connect import _linked_paths
            home, config = _linked_paths(Path(binding["workspace"]), Path(binding["installation"]), None, None)
            # The short-lived Hook process and its workers share the primary
            # installation's storage and policy paths.
            os.environ.update(ALP_HOME=str(home), ALP_CONFIG=str(config))
        if "rollout" in binding:
            from agent_learning.codex_rollout import verify_environment
            verify_environment(binding)
        runtime = Runtime()
        try:
            with hook_writes(runtime, kind):
                stage = "bind_project"
                if "checkout" not in binding:
                    # 已验证的非 Git 子目录沿用安装根，但保留显式路径别名。
                    runtime.project(binding["workspace"])
                # 固定入口／环境模式同时决定故障处理和正常守卫，避免两套策略互相矛盾。
                trusted_mode = explicit_mode or environment_mode
                mode = trusted_mode or ("enforce" if runtime.config["enforce_task_policy"] else "observe")
                runtime.config["enforce_task_policy"] = mode == "enforce"
                stage = "handle_hook"
                if "checkout" in binding or fixed:
                    output = runtime.handle_hook(event, _project_binding=binding)
                else:
                    output = runtime.handle_hook(event)
            stage = "close_runtime"
        finally:
            runtime.close()
        stage = "emit_response"
        if not isinstance(output, dict):
            _failure(kind, mode, "response_invalid")
            return 0
        _emit(output)
    except Exception as exc:
        pending = "checkout" in binding and str(exc) in {
            "conversation is already bound to a different workspace",
            "worktree_project_rebind_requires_closed_task",
            "worktree_project_rebind_requires_idle_operations",
        }
        _failure(kind, mode, "worktree_binding_pending" if pending else "runtime_unavailable",
                 diagnostic="" if pending else stage + "/" + _runtime_reason(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
