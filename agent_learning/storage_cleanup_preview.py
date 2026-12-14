"""Read-only retention preview for derived file-filter diagnostics."""
from __future__ import annotations

import hashlib
import json

_KEPT_PER_VIEW = 101  # work_file_diagnostics.summary reads up to 100 plus one overflow row.
_BATCH_LIMIT = 1000

# Seek to the 101st newest timestamp once per owner in the covering scope
# index. Strict inequality protects the entire boundary tie, just like RANK.
# Find boundaries before excluding recent or pending rows. CROSS JOIN
# keeps the small owner set on the outside of the indexed date-range lookup.
_ELIGIBLE = f"""WITH boundaries AS (
    SELECT a.host, a.conversation,
           (SELECT recent.created FROM work_file_observations AS recent
            WHERE recent.project=a.project AND recent.host=a.host AND recent.conversation=a.conversation
            ORDER BY recent.created DESC LIMIT 1 OFFSET {_KEPT_PER_VIEW - 1}) AS boundary
    FROM work_file_observations AS a WHERE a.project=?
    GROUP BY a.project,a.host,a.conversation HAVING count(*)>{_KEPT_PER_VIEW}
), eligible AS (
    SELECT o.* FROM boundaries AS b CROSS JOIN work_file_observations AS o
    WHERE o.project=? AND o.host=b.host AND o.conversation=b.conversation
    AND o.created<min(?,b.boundary) AND NOT EXISTS (
        SELECT 1 FROM work_capture_pending AS pending
        WHERE pending.project=o.project AND pending.event_id=o.event_id
    )
) """


def cleanup_batch(db, project, cutoff):
    """The oldest exact eligible rows define the next bounded maintenance batch."""
    return [tuple(row) for row in db.execute(
        _ELIGIBLE + "SELECT project,host,conversation,event_id,created,target_count,accepted_count,"
        "filtered_count,reasons FROM eligible ORDER BY created,host,conversation,event_id LIMIT ?",
        (project, project, cutoff, _BATCH_LIMIT),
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
            (project, project, cutoff),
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
