"""An explicit two-release overlap for externally installed Codex projects.

The original installation remains the admission and receipt anchor. A running
entry may only admit *itself*. No command or Python code is loaded from a
handoff file. Removing the file revokes the additional binding.
"""
from __future__ import annotations

import json
from pathlib import Path

from .install_update import safe_path
from .project_admission import _binding, _identity
from .runtime import ContractError


def marker(anchor):
    return safe_path(anchor.with_name("." + anchor.name + ".codex-rollout.json"))


def protect_pair(installation, primary, *, reconnect=False):
    """An ordinary repair or upgrade must not overwrite either live endpoint."""
    from .project_admission import _configured_installation
    if marker(installation).exists():
        raise ContractError("finish the Codex rollout before replacing its original installation")
    try:
        anchor = _configured_installation(primary)
    except (ContractError, OSError, ValueError, TypeError):
        return  # Do not block unrelated legacy exports on unmanaged configuration.
    if anchor and marker(anchor).exists():
        if reconnect:
            raise ContractError("finish the Codex rollout before rewiring this project")
        path = marker(anchor)
        data = _identity(path.parent, path.name)[0]
        if data.get("successor") == str(installation):
            raise ContractError("finish the Codex rollout before replacing the successor")


def compatibility():
    from .knowledge_index import INDEX_VERSION
    from .runtime_storage import STORAGE_SCHEMA
    from .semantic_retrieval import SEMANTIC_INDEX_VERSION
    from .work_memory import WORK_INDEX_VERSION
    return [1, STORAGE_SCHEMA, INDEX_VERSION, WORK_INDEX_VERSION, SEMANTIC_INDEX_VERSION]


def _pair(anchor, successor, old, new, workspace):
    # Only these two legacy releases predate the compatibility field.
    previous = old.get("codex_rollout")
    if previous is None and old["version"] in ("1.4.101", "1.4.102") and old["protocol_version"] == "25":
        previous = [1, 27, 7, 3, 1]
    if (anchor == successor or anchor.parent != successor.parent
            or anchor.parent.is_relative_to(workspace)
            or any(workspace.is_relative_to(root) for root in (anchor, successor))
            or old.get("target_host") != "codex" or new.get("target_host") != "codex"
            or old.get("panel_workspace") != str(workspace) or new.get("panel_workspace") != str(workspace)
            or old["protocol_version"] != new["protocol_version"]
            or new.get("codex_rollout") != compatibility() or previous != new.get("codex_rollout")
            or tuple(map(int, old["version"].split("."))) > tuple(map(int, new["version"].split(".")))
            or old["release_id"] == new["release_id"]
            or old["python"] != new["python"] or old["hook_mode"] != new["hook_mode"]
            or Path(old["runtime_directory"]).parent != Path(new["runtime_directory"]).parent):
        raise ContractError("Codex rollout requires two compatible sibling exports for the same primary project")


def _record(anchor, successor, workspace, home, config):
    for root in (anchor, successor):
        if not safe_path(root / "installation-manifest.json").is_file():
            raise ContractError("Codex rollout requires both installation manifests")
    old, previous = _identity(anchor, "runtime-release.json")
    new, current = _identity(successor, "runtime-release.json")
    _pair(anchor, successor, old, new, workspace)
    return {"schema": 1, "anchor": str(anchor), "successor": str(successor),
            "previous_sha256": previous, "current_sha256": current,
            "home": str(home), "config": str(config)}


def _launcher(fields, receipt, anchor, workspace, env, runtimes):
    from .codex_connect import PLUGIN, _matches_connection, _server_args
    duplicate = fields.get((*PLUGIN, "enabled"))
    if not duplicate or duplicate[2].partition("#")[0].strip() != "false":
        raise ContractError("preserve customized Codex plugin connections")
    for root in runtimes:
        server = {"command": receipt["python"], "cwd": workspace, "args": _server_args(root, anchor)}
        if _matches_connection(fields, server, env):
            return root
    raise ContractError("Codex rollout requires an enabled, unchanged project connector")


def plan(anchor, successor, workspace, home, config, before, primary, host, *, keep, finish, expected):
    """Plan only under the connector's locks, including both installation locks."""
    from .codex_actions import _binding as inspect
    from .codex_connect import PLUGIN, _document, _matches_connection, _server_args
    old = inspect(anchor, workspace)[0]
    new = inspect(successor, workspace)[0]
    if new != expected:
        raise ContractError("Codex rollout destination changed before locking")
    record = _record(anchor, successor, workspace, home, config)
    raw = (json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
    existing = before[marker(anchor)]
    if existing not in (None, raw) or (finish and existing is None):
        raise ContractError("another or incomplete Codex rollout exists; preserved")
    if not before[primary] or not before[host]:
        raise ContractError("Codex rollout requires existing project and host wiring")
    previous, current = Path(old["runtime_directory"]), Path(new["runtime_directory"])
    env = {"ALP_HOME": home, "ALP_CONFIG": config}
    fields = _document(before[primary].decode("utf-8-sig"))[1]
    launcher = _launcher(fields, old, anchor, workspace, env,
                         (previous, current) if existing else (previous,))
    if keep and launcher != previous:
        raise ContractError("cannot restore a legacy launcher during a rollout")
    host_fields = _document(before[host].decode("utf-8-sig"))[1]
    disabled = host_fields.get((*PLUGIN, "enabled"))
    if not disabled or disabled[2].partition("#")[0].strip() != "false":
        raise ContractError("preserve customized Codex plugin connections")
    if not any(_matches_connection(host_fields, {"command": old["python"],
                "args": _server_args(root, inherit_worktrees=True)}, env) for root in (previous, current)):
        raise ContractError("Codex rollout cannot replace a different host connector")
    return None if finish else raw


def admit(binding, runtime, workspace, linked):
    """Verify both receipts, current opt-in and the exact already running release."""
    from .codex_connect import _document, _read_config
    anchor, primary = Path(binding["installation"]), Path(binding["workspace"])
    path = marker(anchor)
    item, _ = _identity(path.parent, path.name)
    successor = safe_path(item["successor"])
    if (type(item.get("schema")) is not int or not isinstance(item["home"], str) or not isinstance(item["config"], str)
            or successor.parent != anchor.parent or item != _record(
                anchor, successor, primary, safe_path(item["home"]), safe_path(item["config"]))):
        raise ContractError("project_installation_invalid")
    raw = _read_config(primary / ".codex/config.toml")
    if not raw:
        raise ContractError("project_installation_invalid")
    fields = _document(raw.decode("utf-8-sig"))[1]
    receipt = _identity(anchor, "runtime-release.json")[0]
    env = {"ALP_HOME": item["home"], "ALP_CONFIG": item["config"]}
    # No transitive handoffs. Validate the sibling against its own release.
    current = _binding(workspace, successor, None, "codex", None, None, linked)
    selected = Path(current["runtime_directory"])
    if runtime is not None and selected != runtime:
        raise ContractError("project_installation_invalid")
    _launcher(fields, receipt, anchor, primary, env, (Path(binding["runtime_directory"]), selected))
    if current.get("checkout") != binding.get("checkout"):
        raise ContractError("project_installation_invalid")
    # Keep the same project/receipt identity for pending operation recovery.
    return dict(binding, release_id=current["release_id"], runtime_directory=str(selected),
                rollout={"successor": str(successor), "receipt_digest": current["receipt_digest"],
                         "hook_mode": receipt["hook_mode"], "previous_runtime": binding["runtime_directory"], **env})


def verify_environment(binding, home=None):
    """Validate inherited process paths; never adopt settings from the marker."""
    from .codex_actions import _paths
    route = binding["rollout"]
    if _paths(home, None) != (Path(route["ALP_HOME"]), Path(route["ALP_CONFIG"])):
        raise ContractError("Codex rollout environment mismatch")


def recheck(workspace, installation, expected):
    from .project_admission import require_project_installation
    if require_project_installation(workspace, installation, runtime_directory=expected["runtime_directory"]) != expected:
        raise ContractError("Codex rollout registration changed")
