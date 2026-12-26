"""Resolve a host-started Codex worker without writing to the checkout."""
from __future__ import annotations

import os
from pathlib import Path
import sys

from .codex_connect import SERVER, _document, _matches_connection, _read_config, _server_args
from .git_worktrees import codex_hook_checkout, linked_worktree_identity
from .install_update import safe_path
from .project_admission import require_project_installation
from .runtime import ContractError


def _local_override(root):
    if (root / ".agents/plugins/agent-learning").exists():
        return True
    raw = _read_config(root / ".codex/config.toml")
    if raw is None:
        return False
    sections, fields = _document(raw.decode("utf-8-sig"))
    return SERVER[:1] in fields or any(key[:len(SERVER)] == SERVER for key in (*sections, *fields))


def inherited_binding(cwd):
    """Only a registered Git checkout may use its primary's managed connection.

    The launcher supplies cwd, interpreter, release and data paths. Never
    execute a project command or adopt an environment from the working tree.
    A missing/mismatched binding leaves the host with UI discovery alone.
    """
    try:
        cwd = codex_hook_checkout(cwd) or safe_path(cwd)
        link = linked_worktree_identity(cwd)
        if not link:
            return None
        for root in (cwd, *cwd.parents):
            if _local_override(root):
                return None
            if root == link.checkout:
                break
        runtime = Path(__file__).resolve().parents[1]
        binding = require_project_installation(link.checkout, host="codex", runtime_directory=runtime)
        if (binding.get("checkout") != str(link.checkout) or binding["workspace"] != str(link.primary)
                or binding["worktree_registration"] != (str(link.git_dir), link.git_dir_identity)):
            return None
        raw = _read_config(link.primary / ".codex/config.toml")
        if not raw:
            return None
        fields = _document(raw.decode("utf-8-sig"))[1]
        # Do not bypass a disabled server, a private tool allowlist or a
        # customized launcher. Those require their own explicit connection.
        server = {"command": sys.executable, "cwd": link.primary,
                  "args": _server_args(runtime, binding["installation"])}
        if not _matches_connection(fields, server, os.environ):
            if "rollout" in binding:
                alternate = binding["rollout"]["previous_runtime"]
            else:
                # A retained worker may see the primary launcher's path change.
                # Accept only the exact verified successor command.
                from .codex_rollout import admit
                alternate = admit(binding, None, cwd, link)["runtime_directory"]
            server["args"] = _server_args(Path(alternate), binding["installation"])
            if not _matches_connection(fields, server, os.environ):
                return None
        return binding
    except (ContractError, KeyError, ValueError, TypeError, OSError, RecursionError):
        return None
