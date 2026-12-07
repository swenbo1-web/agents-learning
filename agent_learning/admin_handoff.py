"""Order a project's evidence corrections and delivery to the local reviewer."""
from contextlib import contextmanager, suppress
import errno
from functools import partial
from hashlib import sha256
from io import UnsupportedOperation
import os
import subprocess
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


def _nonblocking_pipe_writer(fd):
    if os.name != "nt":
        os.set_blocking(fd, False)
        return partial(os.write, fd)

    import ctypes
    import msvcrt
    from ctypes import wintypes

    # Python 3.10/3.11 do not support Windows pipes in os.set_blocking.
    # WriteFile preserves the exact short-write result on all supported Pythons.
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    set_pipe_mode = kernel.SetNamedPipeHandleState
    set_pipe_mode.argtypes = (wintypes.HANDLE, wintypes.LPDWORD, wintypes.LPDWORD, wintypes.LPDWORD)
    set_pipe_mode.restype = wintypes.BOOL
    write_file = kernel.WriteFile
    write_file.argtypes = (wintypes.HANDLE, ctypes.c_char_p, wintypes.DWORD, wintypes.LPDWORD, ctypes.c_void_p)
    write_file.restype = wintypes.BOOL
    handle = msvcrt.get_osfhandle(fd)
    pipe_nowait = wintypes.DWORD(1)
    if not set_pipe_mode(handle, ctypes.byref(pipe_nowait), None, None):
        raise ctypes.WinError(ctypes.get_last_error())

    def write(data):
        written = wintypes.DWORD()
        if not write_file(handle, data, len(data), ctypes.byref(written), None):
            raise ctypes.WinError(ctypes.get_last_error())
        return written.value

    return write


def submit_review_input(process, data, deadline, lock, *, first_write=None):
    """Use deadline-bounded raw writes without leaving work in a background thread."""
    stream = process.stdin
    with lock:
        try:
            fd = stream.fileno()
        except (AttributeError, UnsupportedOperation):
            write = stream.write  # In-memory executor transports have no OS handle.
        else:
            write = _nonblocking_pipe_writer(fd)
        offset = 0
        while offset < len(data):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                # The caller stops the direct process before closing stdin.
                # Bytes already accepted by the pipe cannot be withdrawn.
                raise subprocess.TimeoutExpired("administrator input", 0)
            if offset == 0 and first_write is not None:
                # Only a small, nonblocking write belongs to the admission transaction.
                written = first_write(partial(_write_available, write, data[:4096]))
            else:
                written = _write_available(write, data[offset:offset + 65536])
            if written:
                offset += written
            else:
                time.sleep(min(0.01, remaining))
        stream.close()
        process.stdin = None


def _write_available(write, data):
    try:
        return write(data)
    except BlockingIOError:
        return 0


def stop_review_process(process, *, timed_out=False):
    """Reap the directly owned child without changing the call's recorded result."""
    if process is None:
        return
    with suppress(OSError, subprocess.TimeoutExpired):
        if timed_out or process.poll() is None:
            with suppress(OSError):
                process.kill()
            process.wait(timeout=5)
