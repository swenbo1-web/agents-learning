"""Optional client-side age sealing and one explicit signed HTTPS upload."""
from __future__ import annotations

from contextlib import closing
import hashlib
import http.client
import os
from pathlib import Path
import re
import socket
import ssl
import stat
import subprocess
import tempfile
from threading import Timer
import time
from urllib.parse import urlsplit

from .runtime import ContractError


_CHUNK_BYTES = 1024 * 1024
_MAX_ARTIFACT_BYTES = 8 * 1024**3
_MAX_IDENTITY_BYTES = 64 * 1024
_AGE_SECONDS = 300
_UPLOAD_SECONDS = 300
_IO_SECONDS = 20
_MAX_AGE_HEADER = 64 * 1024
_AGE_VERSION = b"age-encryption.org/v1\n"
_RECIPIENT = re.compile(r"age1(?:pq1)?[ac-hj-np-z02-9]{20,4096}")
_IDENTITY = re.compile(rb"AGE-SECRET-KEY-(?:PQ-)?1[AC-HJ-NP-Z02-9]{20,4096}")
_SHA256 = re.compile(r"[0-9a-f]{64}")


def _source_file(value):
    try:
        path = Path(value).expanduser().absolute()
        metadata = path.lstat()
        if (not stat.S_ISREG(metadata.st_mode) or getattr(metadata, "st_file_attributes", 0) & 0x400
                or not 0 < metadata.st_size <= _MAX_ARTIFACT_BYTES):
            raise ContractError("storage source must be a bounded, regular file")
        return path
    except (OSError, RuntimeError):
        raise ContractError("storage source cannot be opened") from None


def _new_file(value):
    try:
        requested = Path(value).expanduser().absolute()
        path = requested.parent.resolve(strict=True) / requested.name
        if not path.parent.is_dir() or path.exists() or path.is_symlink():
            raise ContractError("storage destination must be a new file in an existing directory")
        return path
    except OSError:
        raise ContractError("storage destination directory cannot be opened") from None


def _fingerprint(metadata):
    return metadata.st_dev, metadata.st_ino, metadata.st_size, metadata.st_mtime_ns


def _age_binary():
    package_root = Path(__file__).resolve().parents[1]
    current = Path.cwd().resolve()
    name = "age.exe" if os.name == "nt" else "age"
    for directory in os.get_exec_path():
        parent = Path(directory)
        if not parent.is_absolute():
            continue
        try:
            installed = (parent / name).resolve(strict=True)
        except (OSError, RuntimeError):
            continue
        if (installed.parent != current and not installed.is_relative_to(package_root)
                and installed.is_file() and os.access(installed, os.X_OK)):
            return str(installed)
    raise ContractError("storage encryption requires an installed age executable on PATH")


def _identity_bytes(path):
    try:
        with _source_file(path).open("rb") as source:
            data = source.read(_MAX_IDENTITY_BYTES + 1)
    except OSError:
        raise ContractError("age identity file cannot be opened") from None
    keys = [line.strip() for line in data.splitlines() if line.strip() and not line.lstrip().startswith(b"#")]
    if len(data) > _MAX_IDENTITY_BYTES or not keys or not all(_IDENTITY.fullmatch(key) for key in keys):
        raise ContractError("storage decryption requires a native age identity file")
    # Pass only validated native keys via stdin. A plugin identity can dispatch
    # an external executable, and a passphrase identity can prompt for input.
    return b"\n".join(keys) + b"\n"


def _require_age(source):
    """Recognize a bounded binary age header without authenticating ciphertext."""
    try:
        if source.readline(len(_AGE_VERSION)) != _AGE_VERSION:
            raise ContractError("storage requires binary age ciphertext")
        remaining = _MAX_AGE_HEADER - len(_AGE_VERSION)
        stanza = False
        while remaining:
            line = source.readline(remaining)
            remaining -= len(line)
            if not line.endswith(b"\n"):
                break
            if line.startswith(b"-> "):
                stanza = True
            if line.startswith(b"--- "):
                mac = re.fullmatch(rb"--- [A-Za-z0-9+/]{43}\n", line)
                if stanza and mac and len(source.read(32)) == 32:
                    return
                break
        raise ContractError("storage age ciphertext header is incomplete or invalid")
    finally:
        source.seek(0)


def _chunks(source, size):
    while size:
        chunk = source.read(min(size, _CHUNK_BYTES))
        if not chunk:
            raise OSError("source size changed")
        size -= len(chunk)
        yield chunk


def _checksum(source, size):
    digest = hashlib.sha256()
    for chunk in _chunks(source, size):
        digest.update(chunk)
    source.seek(0)
    return digest.hexdigest()


def _publish(staged, destination):
    if os.name == "nt":
        staged.rename(destination)  # Windows rename refuses an existing target.
    else:
        os.link(staged, destination)


def _private_output(path):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    return os.fdopen(os.open(path, flags, 0o600), "wb")


def _transform(source, destination, *, recipient=None, identity=None, verify=None):
    source = _source_file(source)
    destination = _new_file(destination)
    initial = _fingerprint(source.stat())
    if recipient is not None and verify is not None:
        verify(source)
    try:
        with tempfile.TemporaryDirectory(prefix=".alp-age-", dir=destination.parent) as temporary:
            staged = Path(temporary) / "output"
            with source.open("rb") as opened, _private_output(staged) as output:
                if _fingerprint(os.fstat(opened.fileno())) != initial:
                    raise ContractError("storage source changed before encryption or decryption")
                executable = _age_binary()
                if recipient is not None:
                    completed = subprocess.run([executable, "--encrypt", "--recipient", recipient],
                        stdin=opened, stdout=output, stderr=subprocess.DEVNULL, timeout=_AGE_SECONDS, check=False)
                else:
                    _require_age(opened)
                    completed = subprocess.run([executable, "--decrypt", "--identity", "-", str(source)],
                        input=identity, stdout=output, stderr=subprocess.DEVNULL, timeout=_AGE_SECONDS, check=False)
                if completed.returncode:
                    raise ContractError("age rejected the storage transformation")
                if (_fingerprint(os.fstat(opened.fileno())) != initial
                        or _fingerprint(source.stat()) != initial):
                    raise ContractError("storage source changed during encryption or decryption")
                output.flush()
                os.fsync(output.fileno())
            size = staged.stat().st_size
            if not 0 < size <= _MAX_ARTIFACT_BYTES:
                raise ContractError("storage transformation output exceeds its file boundary")
            if recipient is None and verify is not None:
                verify(staged)
            with staged.open("rb") as cipher:
                if recipient is not None:
                    _require_age(cipher)
                checksum = _checksum(cipher, size)
            _publish(staged, destination)
    except subprocess.TimeoutExpired:
        raise ContractError("age storage transformation reached its time limit") from None
    except FileExistsError:
        raise ContractError("storage destination already exists") from None
    except OSError:
        raise ContractError("age storage transformation could not access its files or executable") from None
    return {"status": "sealed" if recipient is not None else "unsealed", "path": str(destination),
            "bytes": size, "sha256": checksum}


def seal_archive(source, destination, recipient, *, verify=None):
    """Seal a selected archive for a native age public recipient."""
    if not isinstance(recipient, str) or not _RECIPIENT.fullmatch(recipient):
        raise ContractError("storage encryption requires a native age public recipient")
    return _transform(source, destination, recipient=recipient, verify=verify)


def unseal_archive(source, destination, identity_file, *, verify=None):
    """Decrypt and authenticate age ciphertext before publishing a new file."""
    return _transform(source, destination, identity=_identity_bytes(identity_file), verify=verify)


def validate_upload_url(url):
    """Check the authorized upload URL and preserve the signed path/query exactly."""
    if (not isinstance(url, str) or not 0 < len(url) <= 8192 or not url.isascii() or "\\" in url
            or any(ord(character) <= 32 or ord(character) == 127 for character in url)):
        raise ContractError("storage upload requires a signed HTTPS URL")
    try:
        target = urlsplit(url)
        port = target.port
    except ValueError:
        raise ContractError("storage upload requires a signed HTTPS URL") from None
    if (target.scheme != "https" or not target.hostname or "@" in target.netloc or "#" in url
            or not target.path.startswith("/") or not target.query or (port is not None and port == 0)):
        raise ContractError("storage upload requires a signed HTTPS URL")
    return target.hostname, port, target.path + "?" + target.query


def _socket_deadline(connection, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0 or connection.sock is None:
        raise TimeoutError("storage upload time limit")
    connection.sock.settimeout(min(_IO_SECONDS, remaining))


def _shutdown(socket_stream):
    try:
        socket_stream.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


def _put_ciphertext(source, target, size, checksum, fingerprint):
    hostname, port, resource = target
    deadline = time.monotonic() + _UPLOAD_SECONDS
    receipt = {"bytes": size, "sha256": checksum}
    with closing(http.client.HTTPSConnection(hostname, port, timeout=_IO_SECONDS,
                                             context=ssl.create_default_context())) as connection:
        try:
            connection.connect()
        except (OSError, http.client.HTTPException):
            return {**receipt, "status": "not_uploaded", "reason": "connection_failed"}
        # A response that trickles bytes can survive individual socket timeouts.
        # Interrupt the connected socket at the overall transfer deadline.
        timer = Timer(max(0, deadline - time.monotonic()), _shutdown, args=(connection.sock,))
        timer.daemon = True
        timer.start()
        try:
            _socket_deadline(connection, deadline)
            connection.putrequest("PUT", resource, skip_accept_encoding=True)
            connection.putheader("Content-Length", str(size))
            connection.endheaders()
            streamed = hashlib.sha256()
            for chunk in _chunks(source, size):
                _socket_deadline(connection, deadline)
                connection.send(chunk)
                streamed.update(chunk)
            if streamed.hexdigest() != checksum or _fingerprint(os.fstat(source.fileno())) != fingerprint:
                return {**receipt, "status": "unknown", "reason": "source_changed_during_upload"}
            _socket_deadline(connection, deadline)
            with closing(connection.getresponse()) as response:
                status = response.status
        except (OSError, http.client.HTTPException):
            return {**receipt, "status": "unknown", "reason": "response_unavailable"}
        finally:
            timer.cancel()
    if status in {200, 201, 204}:
        return {**receipt, "status": "uploaded", "http_status": status}
    if 400 <= status < 500 and status != 408:
        return {**receipt, "status": "not_uploaded", "http_status": status, "reason": "remote_rejected"}
    reason = "redirect_refused" if 300 <= status < 400 else "commit_unconfirmed"
    return {**receipt, "status": "unknown", "http_status": status, "reason": reason}


def upload_archive(source, url, *, confirm, expected_sha256=None):
    """Stream binary age ciphertext once to an explicitly approved TLS target."""
    if confirm is not True:
        raise ContractError("storage upload requires --confirm")
    target = validate_upload_url(url)
    if expected_sha256 is not None and (not isinstance(expected_sha256, str)
                                        or not _SHA256.fullmatch(expected_sha256)):
        raise ContractError("storage upload expected checksum must be SHA-256")
    path = _source_file(source)
    try:
        with path.open("rb") as staged:
            _require_age(staged)
            fingerprint = _fingerprint(os.fstat(staged.fileno()))
            size = fingerprint[2]
            if not 0 < size <= _MAX_ARTIFACT_BYTES:
                raise ContractError("storage ciphertext exceeds its file boundary")
            checksum = _checksum(staged, size)
            if ((expected_sha256 is not None and expected_sha256 != checksum)
                    or _fingerprint(os.fstat(staged.fileno())) != fingerprint):
                raise ContractError("storage ciphertext changed before upload")
            # Keep the descriptor pinned from the preflight through the request.
            return _put_ciphertext(staged, target, size, checksum, fingerprint)
    except OSError:
        raise ContractError("storage ciphertext cannot be read or its TLS setup failed") from None
