"""Mask projected session credentials without changing capture identities."""
from __future__ import annotations

import re
from collections.abc import Iterator, Set


_MASK = "[REDACTED]"
_HANDLE_NAME = r"(?:alp[_-]?)?(?:parent[_-]?)?context[_-]?handle"
_FIELD = re.compile(_HANDLE_NAME, re.IGNORECASE | re.ASCII)
# PowerShell's EscapeHtml serializer emits Unicode escapes for quote characters.
# Each escaping alternative consumes one backslash run followed by its own fixed
# terminator, so adding JSON layers does not require repeated unescaping.
_QUOTE = r"(?:\\*[\"']|\\+u002[27])"
_NAMED = re.compile(
    rf"(?P<prefix>(?:(?<!\w)|(?<=\\u002[27])){_HANDLE_NAME}"
    rf"(?:(?:{_QUOTE})?\s*[:=]\s*|\s+)(?:{_QUOTE})?)(?P<value>[a-f0-9]{{24,128}})\b",
    re.IGNORECASE | re.ASCII,
)
_EXACT_FORMAT = re.compile(r"(?<![a-f0-9])[a-f0-9]{32}(?![a-f0-9])", re.IGNORECASE | re.ASCII)


def context_handle_value_spans(text: str) -> Iterator[tuple[int, int]]:
    """Yield exclusive value ranges in the original text for bounded projections."""
    if "handle" in text.lower():
        for match in _NAMED.finditer(text):
            yield match.span("value")


def has_context_handle_text(text: str, *, known_handles: Set[str] = frozenset()) -> bool:
    """Recognize a labeled hex value or an exact issued handle supplied by the caller."""
    if "handle" in text.lower() and _NAMED.search(text):
        return True
    return bool(known_handles and any(match[0].lower() in known_handles for match in _EXACT_FORMAT.finditer(text)))


def redact_context_handle_text(text: str, *, known_handles: Set[str] = frozenset()) -> str:
    """Preserve delimiters and public text, including nested JSON and NULs."""
    if "handle" in text.lower():
        text = _NAMED.sub(r"\g<prefix>" + _MASK, text)
    if known_handles:
        text = _EXACT_FORMAT.sub(lambda match: _MASK if match[0].lower() in known_handles else match[0], text)
    return text


def redact_context_handles(value, *, known_handles: Set[str] = frozenset()):
    """Copy only changed branches of an observable payload."""
    if isinstance(value, str):
        return redact_context_handle_text(value, known_handles=known_handles)
    if isinstance(value, dict):
        projected = value
        for key, item in value.items():
            if _FIELD.fullmatch(key):
                masked = item if isinstance(item, str) and item == _MASK else _MASK
            else:
                masked = redact_context_handles(item, known_handles=known_handles)
            if masked is not item:
                if projected is value:
                    projected = value.copy()
                projected[key] = masked
        return projected
    if isinstance(value, list):
        projected = value
        for index, item in enumerate(value):
            masked = redact_context_handles(item, known_handles=known_handles)
            if masked is not item:
                if projected is value:
                    projected = value.copy()
                projected[index] = masked
        return projected
    return value
