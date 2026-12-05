"""Read-only retention preview for derived file-filter diagnostics."""
from __future__ import annotations

_KEPT_PER_VIEW = 101  # work_file_diagnostics.summary reads up to 100 plus one overflow row.


def preview_cleanup(db, project, cutoff):
    """Count old observations outside every diagnostics window for one project."""
    total, oldest = db.execute(
        "SELECT count(*),min(created) FROM work_file_observations WHERE project=?",
        (project,),
    ).fetchone()
    eligible = reason_bytes = 0
    if total > _KEPT_PER_VIEW and oldest < cutoff:
        # Every supported diagnostics view is a superset of the host/conversation
        # slice. Rank preserves all ties at the recent-window boundary.
        eligible, reason_bytes = db.execute(
            """WITH ranked AS (
                   SELECT event_id,created,reasons,RANK() OVER (
                       PARTITION BY host,conversation ORDER BY created DESC
                   ) AS recent_rank
                   FROM work_file_observations WHERE project=?
               )
               SELECT count(*),coalesce(sum(length(CAST(reasons AS BLOB))),0)
               FROM ranked AS o WHERE created<? AND recent_rank>? AND NOT EXISTS (
                   SELECT 1 FROM work_capture_pending AS pending
                   WHERE pending.project=? AND pending.event_id=o.event_id
               )""",
            (project, cutoff, _KEPT_PER_VIEW, project),
        ).fetchone()
    return {"work_file_observations": {
        "rows_total": total,
        "rows_eligible": eligible,
        "reason_text_bytes_eligible": reason_bytes,
        "protected_recent_rows_per_view": _KEPT_PER_VIEW,
        # Replaying an old hook must still preserve the first observed result.
        "requires_replay_verification": True,
    }}
