"""Verify the on-disk identity of standard linked Git worktrees."""
from __future__ import annotations

from configparser import ConfigParser, Error as ConfigError
from dataclasses import dataclass
import os
from pathlib import Path
import re
import stat

from .install_update import safe_path
from .release import filesystem_path


_MAX_GIT_POINTER = 64 * 1024
_MAX_GIT_CONFIG = 256 * 1024
_HEAD = re.compile(rb"(?:ref: refs/[^\r\n]+|[0-9a-f]{40}|[0-9a-f]{64})")
_CONFIG_SECTION = re.compile(r'(\[[A-Za-z0-9.-]+(?:[ \t]+"(?:[^"\\]|\\.)*")?\])[ \t]*(?:[;#].*)?')


@dataclass(frozen=True)
class LinkedWorktree:
    checkout: Path
    primary: Path
    git_dir: Path
    git_dir_identity: tuple[int, int]


def _read_regular(path: Path, limit: int) -> bytes:
    path = filesystem_path(safe_path(path))
    if not stat.S_ISREG(path.stat().st_mode):
        raise ValueError("Git metadata is not a regular file")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Git metadata is too large")
    return data


def _read_line(path: Path, prefix: bytes = b"") -> bytes:
    line = _read_regular(path, _MAX_GIT_POINTER).rstrip(b"\r\n")
    if not line.startswith(prefix):
        raise ValueError("Git metadata has an invalid prefix")
    line = line[len(prefix):]
    if not line or any(byte < 32 for byte in line):
        raise ValueError("Git metadata must contain one value")
    return line


def _metadata_path(base: Path, data: bytes) -> Path:
    value = Path(os.fsdecode(data))
    if value.anchor and not value.is_absolute():
        raise ValueError("Git pointer has an ambiguous root")
    candidate = base / value
    if ".." in candidate.parts:
        # A relative Git pointer can use '..'. Validate each directory it
        # traverses before collapsing the path so a link cannot change meaning.
        current = Path(candidate.anchor)
        for part in candidate.parts[1:]:
            if part == "..":
                if current == current.parent or not filesystem_path(safe_path(current)).is_dir():
                    raise ValueError("Git pointer has an invalid parent")
                current = current.parent
            else:
                current /= part
        candidate = current
    return safe_path(candidate)


def _registered_marker(registration: Path) -> Path:
    pointer = _read_line(registration / "gitdir")
    try:
        return _metadata_path(registration, pointer)
    except ValueError:
        if os.name != "nt":
            raise

    # Git can record a worktree under a junction while the host supplies the
    # physical checkout path. Only the registered backlink may use that alias.
    alias = Path(os.fsdecode(pointer))
    if not alias.is_absolute() or ".." in alias.parts or alias.name != ".git":
        raise ValueError("invalid Git backlink")
    for entry in (alias, *alias.parents):
        info = filesystem_path(entry).lstat()
        if stat.S_ISLNK(info.st_mode):
            raise ValueError("linked Git backlink")
        if not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            continue
        if (entry in (alias, alias.parent) or not stat.S_ISDIR(info.st_mode)
                or getattr(info, "st_reparse_tag", 0) != stat.IO_REPARSE_TAG_MOUNT_POINT):
            raise ValueError("unsupported Git backlink alias")
    physical = alias.resolve(strict=True)
    if not filesystem_path(physical).samefile(filesystem_path(alias)):
        raise ValueError("Git backlink changed")
    return physical


def _checkout_configuration(path: Path) -> None:
    """Accept ordinary local config and reject checkout indirection."""
    data = _read_regular(path, _MAX_GIT_CONFIG).decode("utf-8-sig")
    lines = []
    for line in data.splitlines():
        line = line.lstrip()
        if line.startswith("["):
            # Git allows assignments after a section header on the same line.
            # Reject that form because ConfigParser would silently drop them.
            section = _CONFIG_SECTION.fullmatch(line)
            if section is None:
                raise ValueError("Unsupported Git config section")
            line = section[1]
        elif line.rstrip().endswith("\\") and not line.startswith(("#", ";")):
            raise ValueError("Unsupported multiline Git configuration")
        lines.append(line)
    config = ConfigParser(delimiters=("=",), inline_comment_prefixes=("#", ";"),
                          interpolation=None, allow_no_value=True, strict=False,
                          default_section="\0")
    config.read_string("\n".join(lines))
    for section in config.sections():
        kind = section.strip().casefold()
        if re.match(r"include(?:if)?(?:[.\s]|$)", kind):
            raise ValueError("Git configuration includes are not checked for primary checkout identity")
        if kind == "core":
            values = config[section]
            bare = values.get("bare", "false")
            if bare and bare.startswith('"') and bare.endswith('"'):
                bare = bare[1:-1]
            if "worktree" in values or bare is None or bare.casefold() not in {"false", "no", "off", "0", ""}:
                raise ValueError("Git metadata does not describe an ordinary checkout")


def _nearest_checkout(workspace: Path) -> Path | None:
    for root in (workspace, *workspace.parents):
        try:
            info = filesystem_path(root / ".git").lstat()
        except FileNotFoundError:
            if root.name.lower() == "local" and root.parent.name.lower() == "build":
                break
            continue
        # Only an ordinary .git directory marks a standalone checkout. A link
        # or malformed gitfile must go through verification, never silently
        # redirect implicit project wiring to the primary checkout.
        if stat.S_ISDIR(info.st_mode) and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            return None
        return root
    return None


def linked_worktree_identity(workspace: str | Path) -> LinkedWorktree | None:
    """Return a registered linked checkout and its primary checkout, if proven."""
    try:
        workspace = Path(workspace)
        if not workspace.is_absolute():
            return None
        workspace = safe_path(workspace)
        if not filesystem_path(workspace).is_dir():
            return None
        checkout = _nearest_checkout(workspace)
        if checkout is None:
            return None
        marker = checkout / ".git"
        registration = _metadata_path(checkout, _read_line(marker, b"gitdir: "))
        common = registration.parent.parent
        if registration.parent.name != "worktrees" or common.name != ".git":
            return None
        if (common.parent == checkout or not filesystem_path(common).is_dir()
                or _metadata_path(registration, _read_line(registration / "commondir")) != common
                or _registered_marker(registration) != marker):
            return None
        if (not _HEAD.fullmatch(_read_line(registration / "HEAD"))
                or not _HEAD.fullmatch(_read_line(common / "HEAD"))
                or not filesystem_path(safe_path(common / "objects")).is_dir()):
            return None
        _checkout_configuration(common / "config")
        for git_dir in (common, registration):
            try:
                _checkout_configuration(git_dir / "config.worktree")
            except FileNotFoundError:
                pass
        info = filesystem_path(registration).stat()
        return LinkedWorktree(checkout=checkout, primary=common.parent, git_dir=registration,
                              git_dir_identity=(info.st_dev, info.st_ino))
    except (ConfigError, OSError, TypeError, ValueError, RuntimeError):
        return None


def codex_hook_checkout(cwd):
    """Accept only a Codex storage junction above a registered Git checkout."""
    if os.name != "nt":
        return None
    try:
        path = Path(cwd)
        root = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "worktrees"
        if not root.is_absolute() or not path.is_absolute() or ".." in path.parts:
            return None
        suffix = path.relative_to(root)
        if not suffix.parts or ".." in root.parts:
            return None
        safe_path(root.parent)
        info = root.lstat()
        if getattr(info, "st_reparse_tag", None) != stat.IO_REPARSE_TAG_MOUNT_POINT:
            return None
        storage = root.resolve(strict=True)
        physical = safe_path(storage / suffix)
        identity = linked_worktree_identity(physical)
        if (not identity or storage not in identity.checkout.parents
                or not physical.samefile(path) or root.resolve(strict=True) != storage):
            return None
        return physical
    except (OSError, ValueError, RuntimeError, TypeError):
        return None


def registered_worktrees(primary: Path) -> tuple[list[LinkedWorktree], list[str]]:
    """Enumerate only registrations that point back to this exact checkout."""
    primary = safe_path(primary)
    common = safe_path(primary / ".git")
    if not filesystem_path(common).is_dir():
        return [], []
    directory = safe_path(common / "worktrees")
    try:
        names = sorted(os.listdir(filesystem_path(directory)))
    except FileNotFoundError:
        return [], []
    verified, skipped = [], []
    for name in names:
        try:
            registration = safe_path(directory / name)
            marker = _registered_marker(registration)
            if marker.name == ".git":
                identity = linked_worktree_identity(marker.parent)
                if (identity and identity.checkout == marker.parent and identity.primary == primary
                        and identity.git_dir == registration):
                    verified.append(identity)
                    continue
        except (OSError, ValueError, RuntimeError):
            pass
        # Do not disclose an unverified backlink or create directories there.
        skipped.append(name)
    return verified, skipped
