"""Typed Antigravity Stop evidence for diagnostics and exact phase recovery."""
from __future__ import annotations

import sqlite3


STOP_INDEX = "antigravity_phase_stop_events"
STOP_FILTER = "type IN ('Stop','AntigravityStop') AND conversation GLOB 'antigravity:*'"


def install(runtime):
    runtime.db.execute("CREATE TABLE IF NOT EXISTS antigravity_stop_diagnostics("
        "event_id TEXT PRIMARY KEY,project TEXT NOT NULL,public_stop_id TEXT UNIQUE,"
        "result TEXT NOT NULL CHECK(result IN ('native_error','not_terminal','boundary_unverified',"
        "'public_missing','public_partial','complete')))")
    # Limit reads to terminal metadata even for a chat with thousands of tools.
    runtime.db.execute(f"CREATE INDEX IF NOT EXISTS {STOP_INDEX} ON events(project,conversation,created) "
                       f"WHERE {STOP_FILTER}")


def result(observed, complete):
    if observed["error"] or observed["terminationReason"].upper() == "ERROR":
        return "native_error"
    if not observed["fullyIdle"] or observed["terminationReason"] not in {"model_stop", "NO_TOOL_CALL"}:
        return "not_terminal"
    coverage = observed["capture_coverage"]
    if (coverage.get("workspace_association") != "installed_workspace"
            or coverage.get("trajectory_identity") != "current"):
        return "boundary_unverified"
    text = observed.get("finalModelOutput")
    if not isinstance(text, str) or not text.strip():
        return "public_missing"
    return "complete" if complete else "public_partial"


def record(runtime, project, event_id, public_stop_id, result):
    try:
        runtime.db.execute("INSERT OR IGNORE INTO antigravity_stop_diagnostics VALUES(?,?,?,?)",
                           (event_id, project, public_stop_id, result))
    except sqlite3.Error:
        # This small projection is optional. Preserve the original native event
        # and let read-only diagnostics report unknown if metadata is absent.
        pass


def complete_public_filter(alias):
    """Writer-side gate for an AG-specific public Stop, including old receipts."""
    body = f"{alias}.payload"
    # Runtime 1.4.71 already marks its AG public projections explicitly. An
    # older partial Stop was valid history and may still exist in an old DB.
    return ("COALESCE((SELECT s.result='complete' FROM antigravity_stop_diagnostics s "
            f"WHERE s.project={alias}.project AND s.public_stop_id={alias}.id), "
            f"CASE WHEN json_valid({body}) THEN "
            f"json_extract({body},'$.source')='antigravity_public_hook' AND "
            f"json_extract({body},'$.completion')='complete' AND "
            f"json_extract({body},'$.termination_reason') IN ('model_stop','NO_TOOL_CALL') AND "
            f"json_extract({body},'$.capture_coverage.workspace_association')='installed_workspace' AND "
            f"json_extract({body},'$.capture_coverage.trajectory_identity')='current' AND "
            f"json_type({body},'$.capture_coverage.finalModelOutput.available')='true' AND "
            f"json_type({body},'$.capture_coverage.finalModelOutput.truncated')='false' AND "
            f"json_type({body},'$.capture_coverage.finalModelOutput.full_original_available')='true' AND "
            f"json_type({body},'$.last_assistant_message')='text' AND "
            f"length(trim(json_extract({body},'$.last_assistant_message')))>0 ELSE 0 END)")


def accepts_public_stop(runtime, project, event_id):
    return runtime.db.execute("SELECT 1 FROM events e WHERE e.project=? AND e.id=? AND "
                              + complete_public_filter("e"), (project, event_id)).fetchone() is not None


def partial_public_filter(alias):
    """Confidently invalid derived work, without discarding unknown old evidence."""
    body = f"{alias}.payload"
    return ("COALESCE((SELECT s.result!='complete' FROM antigravity_stop_diagnostics s "
            f"WHERE s.project={alias}.project AND s.public_stop_id={alias}.id), "
            f"CASE WHEN json_valid({body}) THEN "
            f"json_extract({body},'$.source')='antigravity_public_hook' AND "
            f"json_extract({body},'$.completion')='partial' ELSE 0 END)")
