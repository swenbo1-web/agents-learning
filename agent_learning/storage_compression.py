"""Streaming compression for offline snapshots, project evidence and diagnostics."""
from contextlib import contextmanager
import gzip
import io

from .runtime import ContractError


_XZ_MAGIC = b"\xfd7zXZ\x00"
_XZ_LIMIT = 8 * 1024 * 1024  # preset 3 uses a 4 MiB dictionary


def _xz():
    try:
        import lzma
    except ImportError as exc:
        raise ContractError("XZ archives require Python with lzma support") from exc
    return lzma


def compression_for(target):
    if target.suffix.lower() == ".xz":
        _xz()  # Fail before taking a potentially large snapshot.
        return "xz"
    return "gzip"


def compression_writer(stream, codec, *, gzip_level=4):
    if codec == "xz":
        lzma = _xz()
        return lzma.LZMAFile(stream, mode="wb", format=lzma.FORMAT_XZ, check=lzma.CHECK_CRC64, preset=3)
    return gzip.GzipFile(filename="", mode="wb", fileobj=stream, mtime=0, compresslevel=gzip_level)


class _XZReader(io.RawIOBase):
    """Decode one stream. LZMAFile's reader cannot cap the requested dictionary."""

    def __init__(self, source):
        self.source = source
        lzma = _xz()
        self.decoder = lzma.LZMADecompressor(format=lzma.FORMAT_XZ, memlimit=_XZ_LIMIT)

    def readable(self):
        return True

    def readinto(self, buffer):
        decoder = self.decoder
        if decoder.eof or not buffer:
            return 0
        while True:
            block = b""
            if decoder.needs_input:
                block = self.source.read(65536)
                if not block:
                    raise ContractError("XZ archive is incomplete")
            data = decoder.decompress(block, max_length=len(buffer))
            if decoder.eof:
                if decoder.unused_data or self.source.read(1):
                    raise ContractError("XZ archive has trailing data")
                if decoder.check != _xz().CHECK_CRC64:
                    raise ContractError("XZ archive requires CRC64")
            if data or decoder.eof:
                buffer[:len(data)] = data
                return len(data)


@contextmanager
def compression_reader(path):
    """Use magic bytes because staging and decrypted files have no suffix."""
    with path.open("rb") as source:
        magic = source.read(len(_XZ_MAGIC))
        source.seek(0)
        if magic == _XZ_MAGIC:
            lzma = _xz()
            try:
                with io.BufferedReader(_XZReader(source)) as reader:
                    yield reader
            except lzma.LZMAError as exc:
                raise ContractError("XZ archive is damaged or exceeds the decoder memory limit") from exc
        else:
            with gzip.GzipFile(fileobj=source, mode="rb") as reader:
                yield reader
