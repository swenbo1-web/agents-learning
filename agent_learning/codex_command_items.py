"""On-demand Codex command metadata. No thread resume, tools, text export or model calls."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import threading
from typing import NamedTuple

from .host_cli import _file_identity
from .runtime import ContractError, digest

_TIMEOUT = 20
_PAGE_SIZE = 32
_MAX_PAGES = 16
_MAX_LINE = 8 * 1024 * 1024
_MAX_TOTAL = 32 * 1024 * 1024


class Command(NamedTuple):
    outcome: str
    duration_ms: int | None
    exit_code: int | None
    input_key: str | None
    cwd_scope: str = "unknown"


def with_app_server(cli, workspace, consume):
    """Run a single explicitly selected local binary. Never discover it on PATH."""
    binary = Path(cli)
    names = ("codex.exe",) if os.name == "nt" else ("codex",)
    if (not binary.is_absolute() or binary.drive.startswith("\\\\") or ".." in binary.parts
            or binary.name.lower() not in names or binary.is_relative_to(workspace)):
        raise ContractError("select a trusted absolute Codex binary outside the workspace")
    # The standalone Windows install uses a version-switching bin junction.
    # Pin the operator's explicit choice to its physical file before checking
    # and launching it. Do not relax automatic host discovery in host_cli.
    binary = binary.resolve(strict=True)
    if binary.name.lower() not in names:
        raise ContractError("the selected launcher does not resolve to a Codex binary")
    binary, _ = _file_identity(binary, workspace)
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("ALP_")}
    with subprocess.Popen([str(binary), "app-server", "--listen", "stdio://"], cwd=binary.parent,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as child:
        timer = threading.Timer(_TIMEOUT, child.kill)
        timer.start()
        sequence, remaining = 0, _MAX_TOTAL

        def rpc(method, params):
            nonlocal sequence, remaining
            if method not in ("initialize", "initialized", "thread/read", "thread/items/list"):
                raise ContractError("unsupported Codex diagnostic request")
            request = {"jsonrpc": "2.0", "method": method, "params": params}
            if method != "initialized":
                sequence += 1
                request["id"] = sequence
            child.stdin.write(json.dumps(request).encode() + b"\n")
            child.stdin.flush()
            if "id" not in request:
                return
            while True:
                line = child.stdout.readline(min(remaining, _MAX_LINE) + 1)
                remaining -= len(line)
                if remaining < 0 or len(line) > _MAX_LINE:
                    raise ContractError("Codex command report reached its byte limit")
                if not line:
                    raise ContractError("Codex command report timed out or disconnected")
                message = json.loads(line)
                if not isinstance(message, dict) or "method" in message and "id" in message:
                    raise ContractError("unexpected Codex server request")
                if "id" not in message:
                    continue
                if (type(message["id"]) is not int or message["id"] != sequence
                        or "error" in message or not isinstance(message.get("result"), dict)):
                    raise ContractError("Codex did not provide the requested command metadata")
                return message["result"]

        try:
            rpc("initialize", {"clientInfo": {"name": "agent_learning_report", "version": "1"},
                               "capabilities": {"experimentalApi": True}})
            rpc("initialized", {})
            return consume(rpc)
        except ContractError:
            raise
        except (OSError, ValueError, RecursionError) as exc:
            # JSON errors, server responses and stderr may contain private text.
            raise ContractError("Codex command metadata unavailable") from exc
        finally:
            try:
                try:
                    child.stdin.close()
                    child.wait(timeout=1)
                except (OSError, subprocess.TimeoutExpired):
                    if child.poll() is None:
                        child.kill()
                    child.wait()
            finally:
                timer.cancel()


def _command(item, workspace):
    """Require agreement between a terminal status and an uncoerced integer code."""
    status, code = item.get("status"), item.get("exitCode")
    duration = item.get("durationMs")
    if type(duration) is not int or not 0 <= duration < 2**63:
        duration = None
    if type(code) is not int or not -(2**31) <= code < 2**32:
        code = None
    outcome = "unknown"
    if code is not None:
        if status == "completed" and code == 0:
            outcome = "succeeded"
        if status == "failed" and code != 0:
            outcome = "failed"
    command, cwd = item.get("command"), item.get("cwd")
    # Lexical diagnostic only. Do not access a directory named by a host item
    # or infer project membership from it (another worktree can be valid).
    scope, key = "unknown", None
    if isinstance(cwd, str) and "\x00" not in cwd:
        path = Path(cwd)
        if path.is_absolute() and ".." not in path.parts:
            scope = "thread_workspace" if path.is_relative_to(workspace) else "outside_thread_workspace"
            if isinstance(command, str) and command.strip():
                key = digest([command, cwd])
    return Command(outcome, duration, code, key, scope)


def command_items(rpc, workspace, conversation, turn):
    """Project each page immediately. Never keep command lines or tool outputs."""
    thread = rpc("thread/read", {"threadId": conversation, "includeTurns": False}).get("thread")
    if (not isinstance(thread, dict) or thread.get("id") != conversation
            or not isinstance(thread.get("cwd"), str) or Path(thread["cwd"]) != workspace):
        raise ContractError("select the exact local workspace of this Codex thread")
    cursor, seen, results = None, set(), {}
    for _ in range(_MAX_PAGES):
        page = rpc("thread/items/list", {"threadId": conversation, "turnId": turn,
                                        "sortDirection": "desc", "limit": _PAGE_SIZE, "cursor": cursor})
        entries = page.get("data")
        if not isinstance(entries, list) or len(entries) > _PAGE_SIZE:
            raise ContractError("invalid Codex item page")
        for entry in entries:
            if (not isinstance(entry, dict) or entry.get("turnId") != turn
                    or not isinstance(entry.get("item"), dict)):
                raise ContractError("Codex item outside requested turn")
            item = entry["item"]
            if item.get("type") != "commandExecution":
                continue
            key = item.get("id")
            if not isinstance(key, str) or not key.strip() or len(key) > 512:
                raise ContractError("Codex command identity unavailable")
            operation = digest([conversation, key])
            value = _command(item, workspace)
            if operation in results and results[operation] != value:
                value = Command("ambiguous", None, None, None)
            results[operation] = value
        cursor = page.get("nextCursor")
        if cursor is None:
            return results, False
        if not isinstance(cursor, str) or not 0 < len(cursor) <= 4096 or cursor in seen:
            raise ContractError("invalid Codex item cursor")
        seen.add(cursor)
    return results, True
