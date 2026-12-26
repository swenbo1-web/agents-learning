"""Keep a stage locator visible when a compacted work card becomes an index."""
import re

from .automatic_relevance import _PHASE, single_stage
from .work_handoff import carries_handoff_details


_PART = re.compile(r" \[\d+/\d+\]$")
_BOLD = re.compile(r"^\*\*([^*]+)\*\*(?=\s|$)")


def compact_title(item, limit, *, refresh=False):
    """Keep the host's usual title format unless it loses a stage locator."""
    from .runtime import clip

    raw = item.get("title", "")
    if refresh:
        raw = " ".join(raw.split())
    if (len(raw) > limit > 0 and item.get("type") == "public_summary"
            and item.get("state") == "reported" and item.get("completion", "complete") == "complete"
            and single_stage(raw)):
        title = _stage_title(raw, limit)
        if title:
            return title
        # A shortened claim can lose a trailing qualification. Retain the
        # ordinary head-and-tail fallback even on a temporary refresh.
        return clip(raw, limit)
    if refresh and len(raw) > limit > 0:
        return raw[:limit - 1].rstrip() + "…"
    return clip(raw, limit)


def _stage_title(raw, limit):
    """Shorten the original heading only. Never turn a preview into a new claim."""
    # The public history channel and its evidence grade are already on the card.
    # Remove presentation markup first; often the entire heading then fits.
    title = _BOLD.sub(r"\1", raw.removeprefix("公开工作说明："))
    if len(title) <= limit:
        return title
    if carries_handoff_details(title):
        return None

    part = _PART.search(title)
    suffix = part[0] if part else ""
    room = limit - len(suffix) - 1
    stage = _PHASE.search(title)
    if not stage or room < len(stage[0]) + 2:
        return None

    # Avoid the default middle cut swallowing the phase number. Preserve a
    # complete leading sentence when possible, otherwise use a locator only.
    if stage.end() <= room:
        end = re.search(r"[。！？]|[.!?](?=\s)", title[stage.end():room + 1])
        if end and stage.end() + end.end() <= room:
            return title[:stage.end() + end.end()] + "…" + suffix
        return title[:stage.end()] + "…" + suffix
    start = room - len(stage[0]) - 1
    return title[:start].rstrip() + "…" + stage[0] + "…" + suffix
