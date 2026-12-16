"""Rotate bounded file checks independently of file evidence and delivery receipts."""
from __future__ import annotations

import math
import sqlite3


_REBASE = 10**9


def _rank(value):
    return value if type(value) in (float, int) and math.isfinite(value) and value >= 0 else 0


class FileCheckRotation:
    """Read with the recall snapshot. Persist only ranks in the checked writer."""

    def __init__(self, runtime, owner):
        self.runtime, self.owner = runtime, owner
        self.checked = []
        self.rebased = {}
        self.read_failed = False

    def load(self, rows):
        """Order retained rows, leaving the potentially large file states in recall only."""
        ids = [row["id"] for row in rows]
        marks = ",".join("?" for _ in ids)
        try:
            schedule = {row["memory_id"]: dict(row) for row in self.runtime.db.execute(
                "SELECT memory_id,last_checked,primary_checkout,file_states,uncertainty_token FROM work_file_check_schedule "
                "WHERE project=? AND conversation=? AND agent=? AND memory_id IN (" + marks + ")",
                (*self.owner, *ids))} if ids else {}
        except sqlite3.Error:
            schedule, self.read_failed = {}, True
        self.original = {key: value["last_checked"] for key, value in schedule.items()}
        rows.sort(key=lambda row: _rank(self.original.get(row["id"])))
        if any(value != _rank(value) or _rank(value) >= _REBASE for value in self.original.values()):
            # Preserve the relative order even for malformed or saturated ranks.
            self.rebased = {row["id"]: i for i, row in enumerate(rows)}
        self.fallback = self.read_failed or self.owner in getattr(self.runtime, "_work_file_schedule_failures", ())
        if self.fallback and rows:
            start = getattr(self.runtime, "_work_file_check_fallback", {}).get(self.owner, 0) % len(rows)
            rows[:] = rows[start:] + rows[:start]
        self.with_files = sum(row["shown_file_state"] not in (None, "", "{}") for row in rows)
        return schedule

    def commit(self, *, automatic=False):
        # No backlog and no damaged ranks: a full sweep needs no writer.
        if automatic and not self.fallback and not self.rebased and len(self.checked) == self.with_files:
            return
        failed = self.read_failed
        if not failed and (self.checked or self.rebased):
            ranks = self.rebased.copy()
            base = max((ranks or self.original).values(), default=0)
            ranks.update((key, base + i) for i, key in enumerate(self.checked, 1))
            db = self.runtime.db
            db.execute("SAVEPOINT work_file_check_rotation")
            try:
                # A concurrent delivery may have advanced or evicted a row
                # since recall. Never restore a stale rank or recreate a receipt.
                db.executemany("UPDATE work_file_check_schedule SET last_checked=? "
                    "WHERE project=? AND conversation=? AND agent=? AND memory_id=? AND last_checked IS ?",
                    ((rank, *self.owner, key, self.original[key]) for key, rank in ranks.items() if key in self.original))
                db.executemany("INSERT OR IGNORE INTO work_file_check_schedule(project,conversation,agent,memory_id,last_checked) "
                    "SELECT project,conversation,agent,memory_id,? FROM work_exposures "
                    "WHERE project=? AND conversation=? AND agent=? AND memory_id=?",
                    ((rank, *self.owner, key) for key, rank in ranks.items() if key not in self.original))
            except sqlite3.Error:
                db.execute("ROLLBACK TO work_file_check_rotation")
                failed = True
            finally:
                db.execute("RELEASE work_file_check_rotation")
        failures = set(getattr(self.runtime, "_work_file_schedule_failures", ()))
        if failed:
            cursors = getattr(self.runtime, "_work_file_check_fallback", {})
            cursors[self.owner] = cursors.get(self.owner, 0) + max(1, len(self.checked))
            self.runtime._work_file_check_fallback = dict(list(cursors.items())[-100:])
            failures.add(self.owner)
        else:
            failures.discard(self.owner)
        self.runtime._work_file_schedule_failures = set(list(failures)[-100:])
