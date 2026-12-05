"""Read-only retention preview for derived file-filter diagnostics."""
from __future__ import annotations

import hashlib
import json

_KEPT_PER_VIEW = 101  # work_file_diagnostics.summary reads up to 100 plus one overflow row.
_BATCH_LIMIT = 1000

_ELIGIBLE = """WITH ranked AS (
    SELECT project,host,conversation,event_id,created,target_count,accepted_count,
           filtered_count,reasons,RANK() OVER (
               PARTITION BY host,conversation ORDER BY created DESC
           ) AS recent_rank
    FROM work_file_observations WHERE project=?
), eligible AS (
    SELECT * FROM ranked AS o WHERE created<? AND recent_rank>? AND NOT EXISTS (
        SELECT 1 FROM work_capture_pending AS pending
        WHERE pending.project=? AND pending.event_id=o.event_id
    )
) """


def cleanup_batch(db, project, cutoff):
    """The oldest exact eligible rows define the next bounded maintenance batch."""
    return [tuple(row) for row in db.execute(
        _ELIGIBLE + "SELECT project,host,conversation,event_id,created,target_count,accepted_count,"
        "filtered_count,reasons FROM eligible ORDER BY created,host,conversation,event_id LIMIT ?",
        (project, cutoff, _KEPT_PER_VIEW, project, _BATCH_LIMIT),
    )]


def encode_cleanup(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def cleanup_plan_id(project, cutoff, rows):
    return hashlib.sha256(encode_cleanup([1, project, float(cutoff), rows])).hexdigest()


def preview_cleanup(db, project, cutoff):
    """Count old observations outside every diagnostics window for one project."""
    total, oldest = db.execute(
        "SELECT count(*),min(created) FROM work_file_observations WHERE project=?",
        (project,),
    ).fetchone()
    eligible = reason_bytes = 0
    batch = []
    if total > _KEPT_PER_VIEW and oldest < cutoff:
        # Every supported diagnostics view is a superset of the host/conversation
        # slice. Rank preserves all ties at the recent-window boundary.
        eligible, reason_bytes = db.execute(
            _ELIGIBLE + "SELECT count(*),coalesce(sum(length(CAST(reasons AS BLOB))),0) FROM eligible",
            (project, cutoff, _KEPT_PER_VIEW, project),
        ).fetchone()
        if eligible:
            batch = cleanup_batch(db, project, cutoff)
    return {"work_file_observations": {
        "rows_total": total,
        "rows_eligible": eligible,
        "reason_text_bytes_eligible": reason_bytes,
        "protected_recent_rows_per_view": _KEPT_PER_VIEW,
        "plan_id": cleanup_plan_id(project, cutoff, batch),
        "batch_rows": len(batch),
        "batch_limit": _BATCH_LIMIT,
        "remaining_rows": eligible - len(batch),
        # Execution requires durable exact keys to prevent replay recapture.
        "requires_replay_verification": True,
    }}
