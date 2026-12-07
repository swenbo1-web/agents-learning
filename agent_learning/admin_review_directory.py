"""Own short-lived reviewer files and retry only explicitly retired directories."""
from contextlib import suppress
from hashlib import sha256
from itertools import islice
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
from uuid import uuid4


_REVIEW_NAME = re.compile(r"review-[0-9a-f]{32}\Z")
_RETRY_LIMIT = 8
_SCAN_LIMIT = 64


def _direct_directory(path, parent):
    info = path.lstat()
    reparse = getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    if not stat.S_ISDIR(info.st_mode) or reparse or path.parent != parent or path.resolve(strict=True) != path:
        raise OSError("administrator review directory must be a direct, ordinary directory")


def _remove_review(root, path):
    if not _REVIEW_NAME.fullmatch(path.name):
        raise OSError("invalid administrator review directory name")
    try:
        _direct_directory(path, root)
        shutil.rmtree(path)
    except FileNotFoundError:
        # A concurrent retry may have removed only one child. Keep the marker
        # until the directory itself has gone.
        try:
            path.lstat()
        except FileNotFoundError:
            return
        raise


def _retry_pending(root, pending):
    _direct_directory(pending, root)
    attempted = 0
    with os.scandir(pending) as entries:
        for entry in islice(entries, _SCAN_LIMIT):
            if not _REVIEW_NAME.fullmatch(entry.name) or not entry.is_file(follow_symlinks=False):
                continue
            attempted += 1
            with suppress(OSError):
                _remove_review(root, root / entry.name)
                Path(entry.path).unlink()
            if attempted == _RETRY_LIMIT:
                break


class ReviewDirectory:
    def __init__(self, home):
        # Keep the reviewer's working directory in the system temp area even
        # when the configured knowledge store is inside a project workspace.
        temp = Path(tempfile.gettempdir()).resolve(strict=True)
        owner = os.path.normcase(str(Path(home).resolve(strict=True)))
        identity = sha256(os.fsencode(owner)).hexdigest()[:24]
        self.root = temp / ("alp-review-" + identity)
        self.root.mkdir(mode=0o700, exist_ok=True)
        _direct_directory(self.root, temp)
        if os.name == "posix":
            info = self.root.stat()
            if info.st_uid != os.geteuid() or info.st_mode & 0o077:
                raise OSError("administrator review temp directory must be private")
        self.pending = self.root / "pending"
        with suppress(OSError):
            _retry_pending(self.root, self.pending)
        self.path = self.root / ("review-" + uuid4().hex)
        self.path.mkdir(mode=0o700)

    def cleanup(self):
        try:
            _remove_review(self.root, self.path)
        except OSError:
            # Shutdown and result persistence must not depend on a reader
            # releasing its handle. The next ready review retries this path.
            with suppress(OSError):
                self.pending.mkdir(mode=0o700, exist_ok=True)
                _direct_directory(self.pending, self.root)
                (self.pending / self.path.name).touch(exist_ok=False)
