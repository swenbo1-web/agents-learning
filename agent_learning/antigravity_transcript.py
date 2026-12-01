"""Bounded public fields from the transcript explicitly supplied by an AG hook.

The JSONL schema is checked, never inferred from tools, private databases or
model reasoning.  Unknown layouts leave a capture gap and do not gate the host.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import stat
import time


MAX_SCAN_BYTES = 1024 * 1024
MAX_LINE_BYTES = 256 * 1024
MAX_RECORDS = 1024
READ_SECONDS = .15
_TRANSCRIPT_FILENAMES = ("transcript.jsonl", "transcript_full.jsonl")
_USER_REQUEST_ENVELOPE = re.compile(
    r"<USER_REQUEST>\n(.+)\n</USER_REQUEST>\n<ADDITIONAL_METADATA>\n"
    r"The current local time is: [0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,9})?(?:Z|[+-][0-9]{2}:[0-9]{2})\.\n</ADDITIONAL_METADATA>",
    re.DOTALL,
)


def exported_user_request(text):
    """Project the request from the desktop export's exact timestamp envelope."""
    match = _USER_REQUEST_ENVELOPE.fullmatch(text)
    return match[1] if match else None


def _hash(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=True, separators=(",", ":")).encode()).hexdigest()


def _failure(reason):
    return {"available": False, "reason": reason, "source": "antigravity_transcript"}


def _declared_path(raw):
    native, value, artifact = (raw.get(key) for key in
                               ("conversationId", "transcriptPath", "artifactDirectoryPath"))
    if not all(isinstance(item, str) and item and "\0" not in item for item in (native, value, artifact)):
        return None, "transcript_path_missing"
    try:
        path, root = Path(value), Path(artifact)
        if (not path.is_absolute() or not root.is_absolute()
                or any(part in native for part in ("/", "\\"))
                or value.startswith(("\\\\", "//")) or artifact.startswith(("\\\\", "//"))):
            return None, "transcript_path_invalid"
        if root.name != native or root.parent.name != "brain":
            return None, "transcript_conversation_mismatch"
        # App 2.23 supplies its full JSONL path; other supported surfaces use
        # the compact name. Read only the explicitly supplied native path,
        # never discover or fall back to a sibling transcript.
        logs = root / ".system_generated" / "logs"
        expected = {os.path.normcase(str(logs / name)) for name in _TRANSCRIPT_FILENAMES}
        if os.path.normcase(str(path)) not in expected:
            return None, "transcript_path_invalid"
        return path, None
    except (OSError, ValueError, RuntimeError):
        return None, "transcript_unavailable"


def declared_path_digest(raw):
    """Identify the host-declared location before a delayed file exists."""
    path, _ = _declared_path(raw)
    return _hash(os.path.normcase(str(path))) if path is not None else None


def _regular_path(raw):
    path, reason = _declared_path(raw)
    if path is None:
        return None, reason
    try:
        # Reject reparse points before resolving: a matching spelling must not
        # redirect a public-file read to another conversation or arbitrary file.
        for part in (path, *path.parents):
            info = part.stat(follow_symlinks=False)
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                return None, "transcript_path_redirected"
        path = path.resolve(strict=True)
        if not stat.S_ISREG(path.stat().st_mode):
            return None, "transcript_not_regular"
        return path, None
    except (OSError, ValueError, RuntimeError):
        return None, "transcript_unavailable"


def read_public(raw):
    """Return only structural metadata and explicitly public content fields.

    A bounded tail is sufficient only when its caller can establish the current
    user/window boundary.  ``head_omitted`` never means the whole file was read.
    No source text, private field or filesystem exception is included in errors.
    """
    started = time.monotonic()
    path, reason = _regular_path(raw)
    if path is None:
        return _failure(reason)
    try:
        expected = path.stat(follow_symlinks=False)
        with path.open("rb") as stream:
            before = os.fstat(stream.fileno())
            if (not stat.S_ISREG(before.st_mode) or not stat.S_ISREG(expected.st_mode)
                    or (before.st_dev, before.st_ino) != (expected.st_dev, expected.st_ino)):
                return _failure("transcript_not_regular")
            offset = max(0, before.st_size - MAX_SCAN_BYTES)
            stream.seek(offset)
            data = stream.read(MAX_SCAN_BYTES + 1)
            after = os.fstat(stream.fileno())
        if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != (
                after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns):
            return _failure("transcript_changed_during_read")
        if len(data) > MAX_SCAN_BYTES:
            return _failure("transcript_scan_budget")
        data_offset = offset
        if offset:
            discarded, separator, data = data.partition(b"\n")
            if not separator:
                return _failure("transcript_scan_budget")
            data_offset += len(discarded) + len(separator)
        if data and not data.endswith(b"\n"):
            return _failure("transcript_incomplete_line")
        lines = data.splitlines(keepends=True)
        if len(lines) > MAX_RECORDS:
            return _failure("transcript_scan_budget")
        records, last_step, branch_identity = [], -1, None
        branch_recovered, line_position = False, data_offset
        conflict_through, prefix_conflict_discarded = None, False
        for raw_line in lines:
            position = line_position
            line_position += len(raw_line)
            line = raw_line.rstrip(b"\r\n")
            if time.monotonic() - started > READ_SECONDS:
                return _failure("transcript_read_deadline")
            if not line.strip():
                continue
            if len(line) > MAX_LINE_BYTES:
                return _failure("transcript_line_budget")
            try:
                entry = json.loads(line)
            except (ValueError, UnicodeError, RecursionError):
                return _failure("transcript_invalid_json")
            if not isinstance(entry, dict):
                return _failure("transcript_schema_unknown")
            step = entry.get("step_index")
            if (isinstance(step, bool) or not isinstance(step, int) or not 0 <= step < 2 ** 53
                    or not all(isinstance(entry.get(key), str) for key in ("type", "source", "status"))):
                return _failure("transcript_schema_unknown")
            record = {key: entry[key] for key in ("step_index", "type", "source", "status")}
            public = ((entry["type"], entry["source"]) in {
                ("USER_INPUT", "USER_EXPLICIT"), ("PLANNER_RESPONSE", "MODEL")})
            if public and isinstance(entry.get("content"), str):
                # Escaped lone surrogates are valid JSON strings but cannot be
                # persisted as UTF-8 public text; leave a bounded capture gap.
                entry["content"].encode("utf-8")
                record["content"] = entry["content"]
                truncation = entry.get("truncated_fields", [])
                if (not isinstance(truncation, list) or len(truncation) > 32
                        or any(not isinstance(item, str) for item in truncation)):
                    return _failure("transcript_schema_unknown")
                record["truncated"] = "content" in truncation
            explicit_user = ((record["type"], record["source"], record["status"]) ==
                             ("USER_INPUT", "USER_EXPLICIT", "DONE")
                             and isinstance(record.get("content"), str) and bool(record["content"].strip()))
            complete_user = explicit_user and not record.get("truncated")
            if conflict_through is not None:
                # An old ambiguous prefix cannot certify this invocation. A
                # later complete user above every ambiguous step can start a
                # fresh suffix, subject to the caller's native anchor checks.
                if not complete_user or step <= conflict_through:
                    conflict_through = max(conflict_through, step)
                    continue
                conflict_through = None
                branch_recovered = True
                prefix_conflict_discarded = True
            elif step <= last_step:
                # An explicit user can replace a prior exported suffix. Keep
                # the physical order and discard that entire abandoned branch;
                # never sort or merge competing model/tool records. Consumers
                # must independently bind a recovered branch to a native input.
                records.clear()
                if step == last_step or not complete_user:
                    conflict_through = last_step
                    continue
                branch_recovered = True
            last_step = step
            if explicit_user:
                # Byte position is stable when a bounded tail advances. A fresh
                # physical user line still has a distinct identity even when
                # the host reuses its index and exact public text.
                branch_identity = _hash(["public-user-position", position, record])
            # Do not copy thinking, tool calls/results, arbitrary metadata or any
            # other text from the parsed source object into the public result.
            records.append(record)
            del entry
        if time.monotonic() - started > READ_SECONDS:
            return _failure("transcript_read_deadline")
        if conflict_through is not None:
            return _failure("transcript_step_conflict")
        return {"available": True, "source": "antigravity_transcript", "records": records,
                "head_omitted": bool(offset), "last_step": last_step,
                "file_identity": _hash([before.st_dev, before.st_ino]),
                "path_digest": _hash(os.path.normcase(str(path))),
                "branch_identity": branch_identity, "branch_recovered": branch_recovered,
                "prefix_conflict_discarded": prefix_conflict_discarded}
    except (OSError, ValueError, OverflowError):
        return _failure("transcript_unavailable")
