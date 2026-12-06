"""Order a project's evidence corrections and delivery to the local reviewer."""
from concurrent.futures import Future, TimeoutError
from contextlib import contextmanager
import errno
from hashlib import sha256
import os
import subprocess
from threading import Thread
import time


@contextmanager
def review_input_lock(home, project, *, deadline=None):
    from .runtime import ContractError

    directory = home / "review-handoffs"
    directory.mkdir(exist_ok=True)
    path = directory / (sha256(project.encode("utf-8")).hexdigest() + ".lock")
    stop = time.monotonic() + 2
    if deadline is not None:
        stop = min(stop, deadline)
    # Keep the lock file in place so every opener locks the same inode. The
    # OS releases the lock on close, including if the process crashes.
    with path.open("a+b") as stream:
        while True:
            try:
                if os.name == "nt":
                    import msvcrt
                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise
                remaining = stop - time.monotonic()
                if remaining <= 0:
                    raise ContractError("review input is being handed off; refresh and retry") from exc
                time.sleep(min(0.02, remaining))
        yield


def submit_review_input(process, data, deadline, lock):
    """Transfer the pipe and the lock to a writer until delivery or pipe closure."""
    stream = process.stdin
    completion = Future()

    def deliver():
        try:
            with lock, stream:
                if stream.write(data) != len(data):
                    raise OSError("administrator input was partially written")
        except Exception as exc:
            completion.set_exception(exc)
        else:
            completion.set_result(None)

    writer = Thread(target=deliver, name="alp-review-input", daemon=True)
    try:
        writer.start()
    except RuntimeError as exc:
        lock.close()
        raise OSError("administrator input writer could not start") from exc
    # The main thread can kill and reap the executor on timeout. The writer
    # retains the lock until the pipe closes, even if a child inherited stdin.
    process.stdin = None
    remaining = max(0, deadline - time.monotonic())
    try:
        completion.result(timeout=remaining)
    except TimeoutError as exc:
        raise subprocess.TimeoutExpired("administrator input", remaining) from exc
