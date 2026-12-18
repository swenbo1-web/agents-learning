"""Reduce repeated optional history in Antigravity's temporary input."""
from __future__ import annotations

import sqlite3
import time


REFRESH_SECONDS = 180
_MAX_RECEIPTS = 32
_KEY_PREFIX = "ag-work-refresh:"
_VERIFIED_KEY_PREFIX = _KEY_PREFIX + "verified:"
_RECHECK_FLAGS = (
    "source_changed", "source_files_changed", "file_state_changed", "file_state_unverified",
    "file_projection_incomplete", "candidate_reference_risk", "published_knowledge_risk",
    "pending_counterexample_count",
)


def observed_tool_failure(item):
    return (item.get("state") == "failed" and item.get("type") == "tool_failure"
            and item.get("validation_level") == "tool_observed")


class AntigravityWorkRefresh:
    def __init__(self, runtime, project, conversation, boundary, *, verified_boundary=None):
        self.runtime, self.project, self.conversation = runtime, project, conversation
        self.boundary = boundary
        self.verified_boundary = verified_boundary
        self.full_cards = {}

    def shorten(self, scope, item, card):
        from .runtime import digest, encode

        # A complete short user instruction is already compact. A title-only
        # refresh could cut off a condition and invite another summary read.
        if item.get("_complete_request_label") and card.get("read_required") is False:
            return card
        # Live recovery bypasses this lane. A verified user step can omit an
        # exact old failure that already had a completed delivery in that step.
        observed_failure = observed_tool_failure(item) and bool(card.get("summary"))
        coverage = item.get("coverage") or {}
        if ((item.get("state") not in {"reported", "model_reported"} and not observed_failure)
                or item.get("completion", "complete") != "complete"
                or item.get("reference_role") or item.get("files") or item.get("file_state")
                or not item.get("source_version") or not item.get("source_event_refs")
                or not isinstance(coverage, dict) or (coverage.get("truncated") and not observed_failure)
                or any(item.get(key) for key in _RECHECK_FLAGS)):
            return card
        original = encode(card)
        verified_failure = observed_failure and self.verified_boundary is not None
        if verified_failure:
            lookup_scope = digest([scope, self.boundary, self.verified_boundary])
            key_prefix = _VERIFIED_KEY_PREFIX
        else:
            title = " ".join((item.get("title") or card["title"]).split())
            short = dict(card, title=title[:32].rstrip() + ("…" if len(title) > 32 else ""))
            short.pop("summary", None)
            if len(encode(short)) >= len(original):
                return card
            lookup_scope = digest([scope, self.boundary])
            key_prefix = _KEY_PREFIX
        key = key_prefix + digest([item["source_version"], card])
        try:
            prior = self.runtime.db.execute(
                "SELECT created FROM work_notice_delivery WHERE project=? AND scope=? AND path_key=? "
                "AND conversation=? AND agent=''",
                (self.project, lookup_scope, key, self.conversation)).fetchone()
        except sqlite3.Error:
            return card  # An unavailable optional cache cannot suppress history.
        if prior and isinstance(prior[0], (int, float)):
            if verified_failure:
                return None
            if 0 <= time.time() - prior[0] < REFRESH_SECONDS:
                return short
        self.full_cards[(lookup_scope, key)] = "[工作历史] " + original
        return card

    def commit(self, output):
        """Record full cards in the same transaction as the completed native receipt."""
        if not self.full_cards:
            return
        lines = {line for step in output.get("injectSteps", [])
                 for line in step.get("ephemeralMessage", "").splitlines()}
        recorded = [(scope, key) for (scope, key), line in self.full_cards.items() if line in lines]
        if not recorded:
            return
        db = self.runtime.db
        now = time.time()
        db.execute("SAVEPOINT ag_work_refresh")
        try:
            db.executemany("INSERT OR REPLACE INTO work_notice_delivery VALUES(?,?,'',?,?,?)",
                           ((self.project, self.conversation, scope, key, now) for scope, key in recorded))
            owner = (self.project, self.conversation, len(_KEY_PREFIX), _KEY_PREFIX)
            db.execute("DELETE FROM work_notice_delivery WHERE project=? AND conversation=? AND agent='' "
                       "AND substr(path_key,1,?)=? AND ((created<? AND substr(path_key,1,?)<>?) OR rowid NOT IN ("
                       "SELECT rowid FROM work_notice_delivery WHERE project=? AND conversation=? AND agent='' "
                       "AND substr(path_key,1,?)=? ORDER BY created DESC,rowid DESC LIMIT ?))",
                       (*owner, now - REFRESH_SECONDS, len(_VERIFIED_KEY_PREFIX), _VERIFIED_KEY_PREFIX,
                        *owner, _MAX_RECEIPTS))
        except sqlite3.Error:
            db.execute("ROLLBACK TO ag_work_refresh")
        finally:
            db.execute("RELEASE ag_work_refresh")
