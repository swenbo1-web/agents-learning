"""Explicit Codex project wiring and host UI discovery; no runtime/model calls.

Only owned MCP fields are edited. A lexical TOML scanner preserves unrelated
tables, comments and multiline strings without adding a parser dependency.
"""
from __future__ import annotations

from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import sys
import uuid

from .codex_actions import _binding, _paths, _write_atomic
from .git_worktrees import linked_worktree_identity, registered_worktrees
from .install_update import installation_lock, python_executable, safe_path, validate_previous_release
from .runtime import ContractError


SERVER = ("mcp_servers", "agent_learning")
ENV = (*SERVER, "env")
PLUGIN = ("plugins", "agent-learning@agent-learning-local", "mcp_servers", "agent_learning")
_KEY = re.compile(r'''(?:"(?:\\.|[^"\\])*"|'[^']*'|[A-Za-z0-9_-]+)''')
MAX_CONFIG = 2 * 1024 * 1024


def _string(value):
    value = value.strip()
    match = _KEY.match(value)
    if not match or value[0] not in "\"'" or value[match.end():].strip() and not value[match.end():].lstrip().startswith("#"):
        raise ValueError("expected a TOML string")
    token = match.group()
    return token[1:-1] if token[0] == "'" else json.loads(token)


def _strings(value):
    """Decode only the string-array subset used by MCP argv, including TOML literals."""
    value, offset, result = value.strip(), 1, []
    if not value.startswith("["):
        raise ValueError("expected string array")
    expect_value = True
    while offset < len(value):
        char = value[offset]
        if char.isspace():
            offset += 1
            continue
        if char == "#":
            end = value.find("\n", offset)
            offset = len(value) if end < 0 else end + 1
            continue
        if char == "]":
            tail = value[offset + 1:].strip()
            if tail and not tail.startswith("#"):
                raise ValueError("unexpected array suffix")
            return result
        if char == "," and not expect_value:
            expect_value, offset = True, offset + 1
            continue
        match = _KEY.match(value, offset)
        if not expect_value or not match or char not in "\"'":
            raise ValueError("expected string array member")
        result.append(_string(match.group()))
        expect_value, offset = False, match.end()
    raise ValueError("incomplete string array")


def _key(value):
    if not value:
        raise ContractError("empty Codex configuration key; configuration preserved")
    parts, offset = [], 0
    while offset < len(value):
        match = _KEY.match(value, offset)
        if not match:
            raise ContractError("unsupported Codex configuration key; configuration preserved")
        token = match.group()
        parts.append(_string(token) if token[0] in "\"'" else token)
        offset = match.end()
        while offset < len(value) and value[offset].isspace():
            offset += 1
        if offset == len(value):
            break
        if value[offset] != ".":
            raise ContractError("unsupported Codex configuration key; configuration preserved")
        offset += 1
        while offset < len(value) and value[offset].isspace():
            offset += 1
        if offset == len(value):
            raise ContractError("incomplete Codex configuration key; configuration preserved")
    return tuple(parts)


def _statements(text):
    start = offset = depth = 0
    quote, triple, comment = None, False, False
    while offset < len(text):
        char = text[offset]
        if comment:
            if char == "\n":
                comment = False
        elif quote:
            if quote == '"' and char == "\\":
                offset += 2
                continue
            if triple and text.startswith(quote * 3, offset):
                quote, triple = None, False
                offset += 3
                continue
            if not triple and char == quote:
                quote = None
        elif char == "#":
            comment = True
        elif char in "\"'":
            quote, triple = char, text.startswith(char * 3, offset)
            if triple:
                offset += 3
                continue
        elif char in "[{":
            depth += 1
        elif char in "]}":
            depth -= 1
            if depth < 0:
                raise ContractError("unbalanced Codex configuration; preserved")
        if char == "\n" and quote is None and depth == 0:
            yield start, offset + 1, text[start:offset + 1]
            start = offset + 1
        offset += 1
    if quote is not None or depth:
        raise ContractError("incomplete Codex configuration; preserved")
    if start < len(text):
        yield start, len(text), text[start:]


def _document(text):
    section, sections, entries = (), {}, {}
    # Array instances also own their ordinary/nested subtables. Include every
    # enclosing instance in the key so sibling elements never share fields.
    arrays, instances = 0, {}
    for start, end, raw in _statements(text):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("["):
            # Headers cannot contain multiline strings. A table array is kept
            # distinct so it cannot masquerade as one of our ordinary tables.
            match = re.fullmatch(r"(\[\[?)(.*?)(\]\]?)\s*(?:#[^\n]*)?", stripped)
            if not match or len(match[1]) != len(match[3]):
                raise ContractError("unsupported Codex table header; configuration preserved")
            logical = _key(match[2].strip())
            is_array = match[1] == "[["
            if is_array and any(logical == target[:len(logical)] for target in (SERVER, ENV, PLUGIN)):
                raise ContractError("array Agent Learning configuration requires manual wiring; preserved")
            path = []
            for index, part in enumerate(logical):
                path.append(part)
                parent = tuple(path)
                if is_array and index == len(logical) - 1:
                    arrays += 1
                    instances[parent] = arrays
                if parent in instances:
                    path.extend(("@array", instances[parent]))
            section = tuple(path)
            if section in sections:
                raise ContractError("duplicate Codex configuration table; configuration preserved")
            sections[section] = end
            continue
        match = re.match(r"\s*((?:\"(?:\\.|[^\"\\])*\"|'[^']*'|[A-Za-z0-9_-]+)(?:\s*\.\s*(?:\"(?:\\.|[^\"\\])*\"|'[^']*'|[A-Za-z0-9_-]+))*)\s*=", raw)
        if not match:
            raise ContractError("unsupported Codex assignment; configuration preserved")
        path = (*section, *_key(match[1]))
        if path in entries:
            raise ContractError("duplicate Codex configuration field; preserved")
        entries[path] = (start, end, raw[match.end():].strip())
    return sections, entries


def _owned_server(entries, receipt, *, repair_python=False, desired=None, strict=False):
    command, arguments = entries.get((*SERVER, "command")), entries.get((*SERVER, "args"))
    if strict and ((*SERVER, "url") in entries or (
            not command and not arguments and any(key[:len(SERVER)] == SERVER for key in entries))):
        raise ContractError("existing agent_learning connection is not a managed stdio server; preserved")
    if command is None and arguments is None:
        return
    if command is None or arguments is None:
        raise ContractError("existing agent_learning connection is incomplete; preserved")
    try:
        executable = _string(command[2])
        args = _strings(arguments[2])
        if not isinstance(executable, str) or not isinstance(args, list) or any(not isinstance(x, str) for x in args):
            raise ValueError
        prior_python = python_executable(executable, require_available=not repair_python)
        current_python = python_executable(receipt["python"])
        if (prior_python != current_python and not repair_python) or "serve" not in args:
            raise ValueError
        scripts = [safe_path(item) for item in args if item.replace("\\", "/").endswith("/scripts/learning.py")]
        if len(scripts) != 1:
            raise ValueError
        validate_previous_release(scripts[0].parent.parent)
        if repair_python or strict:
            # Worktree wiring and interpreter repair must never take over
            # another project's UI or a customized command.
            if repair_python and not re.fullmatch(r"(?:python(?:\d+(?:\.\d+)*)?|pypy\d*)(?:\.exe)?", prior_python.name, re.I):
                raise ValueError
            argv = args[1:] if args[:1] == ["-B"] else args
            intended = desired[SERVER]["args"]
            intended = intended[1:] if intended[:1] == ["-B"] else intended
            compatible = [["serve", "--role", "worker"], intended[1:]]
            if intended[-2:] == ["--panel-discovery", "--inherit-worktrees"]:
                compatible.append(intended[1:-1])
            if not argv or safe_path(argv[0]) != scripts[0] or argv[1:] not in compatible:
                raise ValueError
            prior_cwd = entries.get((*SERVER, "cwd"))
            expected_cwd = desired[SERVER].get("cwd")
            if prior_cwd and ((strict and not expected_cwd) or (
                    expected_cwd and safe_path(_string(prior_cwd[2])) != safe_path(expected_cwd))):
                raise ValueError
    except (OSError, ValueError, TypeError, KeyError, ContractError):
        raise ContractError("existing agent_learning connection could not be verified; preserved. "
                            "For an intact installation with a changed Python, use codex-connect --repair-python") from None


def _patch(text, desired, receipt, *, repair_python=False, strict=False):
    sections, entries = _document(text)
    # Inline tables and dotted root assignments would collide with table
    # insertion. Preserve such custom configurations for explicit editing.
    prefixes = {SERVER, ENV, PLUGIN}
    if any(path in entries for target in prefixes for path in (target[:i] for i in range(1, len(target) + 1))):
        raise ContractError("inline Agent Learning configuration requires manual wiring; preserved")
    _owned_server(entries, receipt, repair_python=repair_python, desired=desired, strict=strict)
    edits, additions = [], {}
    for section, fields in desired.items():
        for key, value in fields.items():
            existing = entries.get((*section, key))
            rendered = (key + " = " + json.dumps(value, ensure_ascii=False) + "\n") if value is not None else ""
            if existing:
                edits.append((existing[0], existing[1], rendered))
            elif value is not None:
                additions.setdefault(section, []).append(rendered)
    for section, lines in additions.items():
        if section in sections:
            edits.append((sections[section], sections[section], "".join(lines)))
        else:
            header = ".".join(part if re.fullmatch(r"[A-Za-z0-9_-]+", part) else json.dumps(part) for part in section)
            edits.append((len(text), len(text), "\n[" + header + "]\n" + "".join(lines)))
    for start, end, value in sorted(edits, key=lambda item: (item[0], item[1]), reverse=True):
        text = text[:start] + value + text[end:]
    _document(text)
    return text


def _read_config(path):
    safe_path(path)
    if not path.exists():
        return None
    if path.is_file():
        with path.open("rb") as stream:
            raw = stream.read(MAX_CONFIG + 1)
        if len(raw) <= MAX_CONFIG:
            return raw
    raise ContractError(f"Codex configuration is not a bounded file; preserved: {path}")


def _server_args(runtime, installation=None, *, inherit_worktrees=False):
    argv = ["-B", str(runtime / "scripts/learning.py"), "serve", "--role", "worker"]
    if installation:
        return [*argv, "--panel-installation", str(installation)]
    argv.append("--panel-discovery")
    if inherit_worktrees:
        argv.append("--inherit-worktrees")
    return argv


def _inheritance_fields(entries, *, primary):
    """Check policy separately from the exact command and path checks.

    Timeouts and opt-in approvals on a primary are not restrictions. They
    remain local. Never inherit around a tool filter or an unknown setting.
    """
    required = {(*SERVER, name) for name in ("command", "args", "enabled")}
    if primary:
        required.add((*SERVER, "cwd"))
    required.update((*ENV, name) for name in ("ALP_HOME", "ALP_CONFIG"))
    if not required <= entries.keys() or entries[(*SERVER, "enabled")][2].partition("#")[0].strip() != "true":
        return False
    for key, (_, _, value) in entries.items():
        if key[:len(SERVER)] != SERVER or key in required:
            continue
        suffix = key[len(SERVER):]
        if suffix in (("startup_timeout_sec",), ("startup_timeout_ms",), ("tool_timeout_sec",)):
            continue
        if (primary and len(suffix) == 3 and suffix[0] == "tools" and suffix[2] == "approval_mode"
                and _string(value) == "approve"):
            continue
        return False
    return True


def _matches_connection(entries, server, env):
    """Compare parsed values. Never run a command or adopt paths from TOML."""
    try:
        cwd = server.get("cwd")
        if (not _inheritance_fields(entries, primary=cwd is not None)
                or Path(_string(entries[(*SERVER, "command")][2])) != Path(server["command"])
                or _strings(entries[(*SERVER, "args")][2]) != server["args"]
                or cwd is not None and Path(_string(entries[(*SERVER, "cwd")][2])) != Path(cwd)):
            return False
        for key in ("ALP_HOME", "ALP_CONFIG"):
            actual, expected = Path(_string(entries[(*ENV, key)][2])), Path(env[key])
            if not actual.is_absolute() or not expected.is_absolute() or safe_path(actual) != safe_path(expected):
                return False
        return True
    except (ContractError, KeyError, TypeError, ValueError, OSError):
        return False


def _linked_paths(primary, installation, home, config):
    """Use the same knowledge directory and configuration as the primary connector."""
    from .project_admission import _configured_installation

    try:
        if _configured_installation(primary) != installation:
            return _paths(home, config)
        raw = _read_config(primary / ".codex/config.toml")
        if raw is None:
            raise ValueError("primary configuration disappeared")
        _, entries = _document(raw.decode("utf-8-sig"))
        paths = []
        for key, override in (("ALP_HOME", home), ("ALP_CONFIG", config)):
            field = entries.get((*ENV, key))
            if field is None:
                paths.append(override)
                continue
            value = Path(_string(field[2]))
            if not value.is_absolute():
                raise ValueError("primary connector paths must be absolute")
            value = safe_path(value)
            if override is not None and safe_path(override) != value:
                raise ContractError("linked worktree must use the primary connector's " + key)
            paths.append(value)
    except ContractError:
        raise
    except (OSError, ValueError, RecursionError):
        raise ContractError("primary Codex connector configuration could not be verified") from None
    return _paths(*paths)


def _verify_link(identity, installation, runtime, home, config):
    """Recheck registration, project admission and primary data paths just before writing."""
    from .project_admission import require_project_installation
    try:
        verified = require_project_installation(identity.checkout, host="codex", runtime_directory=runtime)
        if (verified.get("installation") == str(installation)
                and verified.get("checkout") == str(identity.checkout)
                and verified.get("workspace") == str(identity.primary)
                and verified.get("worktree_registration") == (str(identity.git_dir), identity.git_dir_identity)
                and _linked_paths(identity.primary, installation, home, config) == (home, config)):
            return
    except (OSError, ValueError):
        pass
    raise ContractError(f"linked Git worktree changed during connection; configuration preserved: {identity.checkout}")


def _generated_connector(raw, desired, receipt):
    """Only remove a complete file we could have generated for this checkout.

    Match the exact interpreter, installation, paths, flags and formatting.
    The old script may differ after an upgrade, but must still be authentic.
    """
    if not raw:
        return False
    try:
        entries = _document(raw.decode("utf-8"))[1]
        argv = _strings(entries[(*SERVER, "args")][2])
        intended = desired[SERVER]["args"]
        if len(argv) != len(intended) or argv[:1] != intended[:1] or argv[2:] != intended[2:]:
            return False
        previous = {**desired, SERVER: dict(desired[SERVER], args=argv)}
        if _patch("", previous, receipt).encode("utf-8") != raw:
            return False
        _owned_server(entries, receipt, desired=desired, strict=True)
        return True
    except (OSError, ValueError, TypeError, KeyError, ContractError):
        return False


def connect(installation, workspace=None, *, home=None, config=None, codex_home=None, check=False,
            repair_python=False, all_worktrees=False, consolidate_worktrees=False,
            rolling_from=None, keep_project_launcher=False, finish_rollout=False, offline_rollout=False):
    """Wire one project. Separate connectors are an explicit compatibility option."""
    if any(type(flag) is not bool for flag in (check, repair_python, all_worktrees, consolidate_worktrees,
                                                keep_project_launcher, finish_rollout, offline_rollout)):
        raise ContractError("Codex connection options must be boolean")
    if (((keep_project_launcher or finish_rollout or offline_rollout) and not rolling_from)
            or (keep_project_launcher and finish_rollout)):
        raise ContractError("choose one rollout step with --rolling-from")
    if consolidate_worktrees and (all_worktrees or repair_python):
        raise ContractError("consolidate worktree connections separately from batch wiring or Python repair")
    receipt, installation, workspace = _binding(installation, workspace, allow_linked=True, use_current_checkout=True)
    runtime_package = Path(receipt["runtime_directory"]) / "agent_learning"
    primary = safe_path(receipt["panel_workspace"])
    anchor = safe_path(rolling_from) if rolling_from is not None else None
    if anchor and (repair_python or all_worktrees or consolidate_worktrees or primary != workspace
                   or anchor == installation or anchor.parent != installation.parent):
        raise ContractError("roll out only sibling installations at the primary workspace")
    if not (runtime_package / "codex_connect.py").is_file():
        raise ContractError("upgrade the project plugin before connecting native UI discovery")
    inheritance = (runtime_package / "codex_inheritance.py").is_file()
    if consolidate_worktrees and not inheritance:
        raise ContractError("upgrade the project plugin before consolidating worktree connections")
    links, skipped, retained = [], [], []
    from_link = workspace != primary
    if all_worktrees or consolidate_worktrees:
        links, skipped = registered_worktrees(primary)
        if workspace != primary and not any(link.checkout == workspace for link in links):
            raise ContractError("current Git worktree changed during discovery; configuration preserved")
        workspace = primary
    elif workspace != primary:
        identity = linked_worktree_identity(workspace)
        if not identity or identity.checkout != workspace or identity.primary != primary:
            raise ContractError("linked Git worktree changed during discovery; configuration preserved")
        if inheritance:
            workspace = primary
        else:
            links = [identity]
    if links and not (runtime_package / "git_worktrees.py").is_file():
        raise ContractError("upgrade the project plugin before using a linked worktree")
    from .installation_health import python_health
    interpreter = python_health(receipt["python"], probe=True)
    if not interpreter["usable"]:
        raise ContractError("installed Python failed preflight; run installation-check and repair-python --confirm")
    worktree_mode = all_worktrees or consolidate_worktrees or from_link
    if worktree_mode:
        home, config = _linked_paths(primary, installation, home, config)
    else:
        home, config = _paths(home, config)
    codex_home = safe_path(codex_home or os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    global_path = safe_path(codex_home / "config.toml")
    project_path = safe_path(workspace / ".codex/config.toml")
    if consolidate_worktrees and not (global_path.is_file() and project_path.is_file()):
        raise ContractError("connect the primary project first; configuration preserved")
    discovery = _server_args(runtime_package.parent, inherit_worktrees=inheritance)
    worker = _server_args(runtime_package.parent, anchor if anchor and not finish_rollout else installation)
    projects = {project_path: workspace}
    registrations = {}
    for link in links:
        path = safe_path(link.checkout / ".codex/config.toml")
        if consolidate_worktrees and not path.exists():
            continue  # Even a temporary lock would create a branch .codex directory.
        if (any(path.is_relative_to(root) for root in (installation, runtime_package.parent, primary / ".git"))
                or (link.checkout / ".agents/plugins/agent-learning").exists()):
            raise ContractError(f"worktree has an isolated installation or unsafe configuration path: {link.checkout}")
        projects[path] = link.checkout
        registrations[path] = link
    if global_path in projects or global_path == primary / ".codex/config.toml":
        raise ContractError("Codex home and project configuration must be separate")
    # Lock in a common order. Publish the primary before checking inherited admission.
    paths = [global_path, *projects]
    if anchor:
        from .codex_rollout import marker, plan
        route = marker(anchor)
        if route in paths:
            raise ContractError("rollout registration must be separate from Codex configuration")
    with ExitStack() as stack:
        if not check:
            for path in sorted(paths + ([anchor, installation, route] if anchor else []), key=str):
                link = registrations.get(path)
                if link and linked_worktree_identity(link.checkout) != link:
                    raise ContractError(f"linked Git worktree changed during connection: {link.checkout}")
                stack.enter_context(installation_lock(path))
        before, after = {}, {}
        if not anchor and not check:
            from .codex_rollout import protect_pair
            protect_pair(installation, primary, reconnect=True)
        inheritable = inheritance
        for path in paths:
            root = projects.get(path)
            args = worker if root else discovery
            desired = {SERVER: {"command": receipt["python"], "args": args,
                                "cwd": str(root) if root else None, "enabled": True},
                       ENV: {"ALP_HOME": str(home), "ALP_CONFIG": str(config)}, PLUGIN: {"enabled": False}}
            before[path] = _read_config(path)
            if keep_project_launcher and path == project_path:
                after[path] = before[path]
                continue
            if consolidate_worktrees and path in registrations:
                after[path] = before[path]
                if _generated_connector(before[path], desired, receipt):
                    after[path] = None
                elif before[path]:
                    retained.append(str(path))
                continue
            try:
                text = before[path].decode("utf-8-sig") if before[path] is not None else ""
                if consolidate_worktrees:
                    # Cleanup must never enable, install or retarget a connection.
                    if not _matches_connection(_document(text)[1], desired[SERVER], desired[ENV]):
                        raise ContractError("verify the primary and host connections first; configuration preserved")
                    after[path] = before[path]
                    continue
                if from_link and inheritance and not all_worktrees:
                    enabled = _document(text)[1].get((*SERVER, "enabled"))
                    if enabled and enabled[2].partition("#")[0].strip() != "true":
                        raise ContractError("disabled Codex connection; configuration preserved")
                after[path] = _patch(text, desired, receipt, repair_python=repair_python,
                                     strict=worktree_mode).encode("utf-8")
                if len(after[path]) > MAX_CONFIG:
                    raise ContractError("updated configuration would exceed the size limit; preserved")
                if inheritable and path not in registrations:
                    inheritable = _matches_connection(_document(after[path].decode("utf-8"))[1],
                                                       desired[SERVER], desired[ENV])
                    if not inheritable and from_link and not all_worktrees:
                        raise ContractError("custom policy prevents worktree inheritance; configuration preserved")
            except ContractError as exc:
                raise ContractError(f"{exc} ({path})") from None
            except (ValueError, UnicodeError, RecursionError):
                raise ContractError(f"Codex configuration could not be verified; preserved: {path}") from None
        if anchor:
            before[route] = _read_config(route)
            after[route] = plan(anchor, installation, workspace, home, config, before, project_path, global_path,
                                keep=keep_project_launcher, finish=finish_rollout, expected=receipt)
            # Publish permission before the new command. Remove it last when retiring the old link.
            paths = [*paths, route] if finish_rollout else [route, *paths]
        changed = [path for path in paths if before[path] != after[path]]
        result = {"status": "needs_connection" if check and changed else "connected", "workspace": str(workspace),
                  "project_config": str(project_path), "host_config": str(global_path), "changes_needed": [str(p) for p in changed],
                  "menu_scope": "host", "controls_scope": "installed_project", "desktop_render_verified": False,
                  "restart_required": bool(changed), "administrator_started": False, "interpreter": interpreter}
        result["worktree_inheritance"] = inheritable
        result["changed_configs"] = []
        if anchor:
            step = "finish" if finish_rollout else "overlap"
            launcher = "previous" if keep_project_launcher else "current"
            result.update(previous_installation=str(anchor), hook_trust_verified=False)
            if changed:
                # Even --keep-project-launcher can change the shared discovery command.
                # Recheck on apply under the installation/config locks, before backups.
                from .upgrade_activity import codex_upgrade_check
                guard = codex_upgrade_check(home, offline_rollout=offline_rollout)
                if guard["status"] == "deferred":
                    return {**result, **guard, "restart_required": False, "pending_rollout": step,
                            "pending_installation": str(installation), "planned_project_launcher": launcher}
                result["activity_check"] = guard["activity_check"]
                if guard["status"] == "offline":
                    result["offline_rollout"] = True
            result.update(rollout=step, installation=str(installation), project_launcher=launcher)
        if consolidate_worktrees:
            result["redundant_configs"] = [str(path) for path in changed if after[path] is None]
            result["preserved_configs"] = retained
        if worktree_mode:
            result["primary_workspace"] = str(primary)
            result["worktrees"] = []
            for path, root in projects.items():
                status = "needs_connection" if check and path in changed else "connected"
                if consolidate_worktrees and path in registrations:
                    status = ("redundant" if check else "inherited") if path in changed else "preserved"
                result["worktrees"].append({"workspace": str(root), "project_config": str(path),
                                            "primary": root == primary, "status": status})
            if skipped:
                result.update(status="partial", skipped_registrations=skipped)
        if check and changed:
            script = Path(__file__).resolve().parents[1] / "scripts/learning.py"
            entry = [str(script)] if script.is_file() else ["-m", "agent_learning.cli"]
            result["connect_argv"] = [sys.executable, "-B", *entry, "--workspace", str(workspace),
                "--home", str(home), "codex-connect", "--installation", str(installation),
                "--config", str(config), "--codex-home", str(codex_home)]
            if all_worktrees:
                result["connect_argv"].append("--all-worktrees")
            if consolidate_worktrees:
                result["connect_argv"].append("--consolidate-worktrees")
            if repair_python:
                result["connect_argv"].append("--repair-python")
            if anchor:
                result["connect_argv"].extend(["--rolling-from", str(anchor)])
                if keep_project_launcher:
                    result["connect_argv"].append("--keep-project-launcher")
                if finish_rollout:
                    result["connect_argv"].append("--finish-rollout")
                if offline_rollout:
                    result["connect_argv"].append("--offline-rollout")
        if check or not changed:
            return result
        backup = safe_path(codex_home / "agent-learning-backups" / uuid.uuid4().hex)
        backup.mkdir(parents=True, exist_ok=False)
        written = []
        try:
            _write_atomic(backup / "paths.json", (json.dumps([str(p) for p in changed], ensure_ascii=False) + "\n").encode("utf-8"))
            for index, path in enumerate(changed):
                if path in registrations:
                    _verify_link(registrations[path], installation, runtime_package.parent, home, config)
                if _read_config(path) != before[path]:
                    raise ContractError("Codex configuration changed during connection; preserved")
                if before[path] is not None:
                    _write_atomic(backup / (str(index) + ".toml"), before[path])
                if after[path] is None:
                    if (_read_config(global_path) != after[global_path]
                            or _read_config(project_path) != after[project_path]):
                        raise ContractError("project wiring changed during consolidation")
                    if ((path in registrations and linked_worktree_identity(registrations[path].checkout) != registrations[path])
                            or _read_config(path) != before[path]):
                        raise ContractError("worktree changed during consolidation; configuration preserved")
                    path.unlink()
                else:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    _write_atomic(path, after[path])
                written.append(path)
            if anchor and any(_read_config(path) != after[path] for path in paths):
                raise ContractError("Codex rollout changed while publishing; preserved concurrent edits")
        except BaseException as cause:
            unresolved = []
            for path in reversed(written):
                try:
                    if _read_config(path) != after[path]:
                        unresolved.append(str(path))
                    elif before[path] is None:
                        path.unlink()
                    else:
                        _write_atomic(path, before[path])
                except (OSError, ContractError):
                    unresolved.append(str(path))
            if unresolved:
                raise ContractError(f"Codex connection rollback incomplete for {unresolved}; backups: {backup}") from cause
            raise
        return {**result, "changes_needed": [], "changed_configs": [str(p) for p in changed], "backup_directory": str(backup)}
