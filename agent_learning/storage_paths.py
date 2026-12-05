"""Filesystem guards for publishing standalone SQLite files."""

import os

from .runtime import ContractError


def require_no_sqlite_companions(path):
    """Reject names where SQLite might replay a previous database's journal."""
    for suffix in ("-wal", "-shm", "-journal"):
        if os.path.lexists(path.with_name(path.name + suffix)):
            raise ContractError("SQLite destination has existing sidecar files; choose a clean filename")
