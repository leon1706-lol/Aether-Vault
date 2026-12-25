"""`avz1`: the compressed form of a file object, used by the local object store and the upload wire.

An object's id is always the sha256 of its RAW bytes; this module only changes how those bytes are stored or sent.
Layout: `AVZ\\x01`, codec (0 stored, 1 zstd), stride (1, 2 or 4), raw length (8 bytes, little endian), then the payload.
With stride > 1 every 4 MiB block is regrouped by byte lane before compression (an exponent byte next to an exponent
byte compresses far better than interleaved bf16/fp16/fp32 weights). Each block is its own zstd frame, so a byte range is
read without decoding what lies before it (`iter_range`); objects written as one frame stay readable. Lives in `av_server` because the server never
imports `av_cli`; the CLI imports it from here, like `relpath`.
"""
from __future__ import annotations

import hashlib
import os
import secrets
from collections import deque
from pathlib import Path
from typing import BinaryIO, Callable, Iterator

MAGIC = b"AVZ\x01"
HEADER_LEN = 14
CODEC_STORED, CODEC_ZSTD = 0, 1
STRIDES = (1, 2, 4)
MIN_SIZE = 1024 * 1024  # smaller objects are never worth a header and a codec pass
BLOCK = 4 * 1024 * 1024
SAMPLE = 256 * 1024  # enough to tell a stride apart; a 3-probe pass over 1 MiB cost ~2 ms per object
THREADED_FROM = 32 * 1024 * 1024
EARLY_ACCEPT = 0.25  # a stride that already shrinks the sample this far is not worth comparing against the others
MIN_SAVING = 0.10  # the sample must shrink by this much, else the object stays raw
LEVEL = 3
ENCODING = "avz1"  # wire name, advertised by the registry's /api/health and sent as X-AV-Object-Encoding


class CodecError(ValueError):
    """The bytes are not a well-formed `avz1` object."""


def _zstd():
    import zstandard

    return zstandard


def header(codec: int, stride: int, raw_len: int) -> bytes:
    return MAGIC + bytes((codec, stride)) + raw_len.to_bytes(8, "little")


def parse_header(buf: bytes) -> tuple[int, int, int]:
    """(codec, stride, raw length) of an `avz1` header; CodecError when it is not one."""
    if len(buf) < HEADER_LEN or buf[:4] != MAGIC:
        raise CodecError("not an avz1 object")
    codec, stride = buf[4], buf[5]
    if codec not in (CODEC_STORED, CODEC_ZSTD) or stride not in STRIDES or (codec == CODEC_STORED and stride != 1):
        raise CodecError("unknown avz1 codec or stride")
    return codec, stride, int.from_bytes(buf[6:HEADER_LEN], "little")


def group(block: bytes, stride: int) -> bytes:
    """`block` regrouped lane by lane (bytes 0, s, 2s, ... then 1, s+1, ...)."""
    return block if stride == 1 else b"".join(block[lane::stride] for lane in range(stride))


PREFERRED_UNGROUP = "auto"  # AV Driver's tuning may name the kernel it measured fastest


def _native_ungroup() -> Callable[[bytes, int, str], bytes] | None:
    """The C++ kernel when the compiled core is installed (the registry may run without it)."""
    try:
        import aether_core
    except ImportError:
        return None
    return getattr(aether_core, "ungroup", None)


def ungroup(block: bytes, stride: int) -> bytes:
    """Inverse of `group` for a block of any length."""
    if stride == 1:
        return block
    native = _native_ungroup()
    if native is not None:
        return native(bytes(block), stride, PREFERRED_UNGROUP)
    out = bytearray(len(block))
    at = 0
    for lane in range(stride):
        count = len(range(lane, len(block), stride))
        out[lane::stride] = block[at:at + count]
        at += count
    return bytes(out)


def pick_stride(sample: bytes) -> int | None:
    """The stride that compresses `sample` best, or None when nothing saves MIN_SAVING (the object stays raw)."""
    if not sample:
        return None
    zstd = _zstd()
    best_stride, best = None, len(sample) * (1 - MIN_SAVING)
    for stride in STRIDES:
        size = len(zstd.ZstdCompressor(level=1).compress(group(sample, stride)))
        if size < best:
            best_stride, best = stride, size
            if size < len(sample) * EARLY_ACCEPT:
                break
    return best_stride


def encode_stream(src: BinaryIO, raw_len: int, dst: BinaryIO, stride: int, level: int = LEVEL) -> int:
    """Writes the `avz1` form of `raw_len` bytes read from `src` to `dst`; returns the bytes written."""
    zstd = _zstd()
    start = dst.tell()
    dst.write(header(CODEC_ZSTD, stride, raw_len))

    def blocks() -> Iterator[bytes]:
        remaining = raw_len
        while remaining:
            block = src.read(min(BLOCK, remaining))
            while block and len(block) < min(BLOCK, remaining):  # a short read must not move the block borders
                more = src.read(min(BLOCK, remaining) - len(block))
                if not more:
                    break
                block += more
            if len(block) < min(BLOCK, remaining):
                raise CodecError("source ended before its declared length")
            remaining -= len(block)
            yield block

    def frame(block: bytes) -> bytes:
        return zstd.ZstdCompressor(level=level).compress(group(block, stride))

    workers = min(8, os.cpu_count() or 1) if raw_len >= THREADED_FROM else 1  # threads cost more than they save on small inputs
    if raw_len == 0:
        dst.write(frame(b""))
    elif workers == 1:
        for block in blocks():
            dst.write(frame(block))
    else:
        from concurrent.futures import ThreadPoolExecutor  # here, so that `av status` does not pay for it

        with ThreadPoolExecutor(workers) as pool:
            waiting: deque = deque()
            for block in blocks():
                waiting.append(pool.submit(frame, block))
                if len(waiting) > workers:  # bounded: a few blocks in memory, written in order
                    dst.write(waiting.popleft().result())
            while waiting:
                dst.write(waiting.popleft().result())
    return dst.tell() - start


def _frame_span(fh: BinaryIO, at: int) -> tuple[int, int] | None:
    """(raw bytes, compressed bytes) of the zstd frame at `at`, from its headers alone; None when it does not say."""
    zstd = _zstd()
    fh.seek(at)
    head = fh.read(18)
    try:
        size = zstd.get_frame_parameters(head).content_size
        offset = zstd.frame_header_size(head)
        checksum = zstd.get_frame_parameters(head).has_checksum
    except zstd.ZstdError:
        return None
    if size in (zstd.CONTENTSIZE_UNKNOWN, zstd.CONTENTSIZE_ERROR):
        return None
    while True:
        fh.seek(at + offset)
        raw = fh.read(3)
        if len(raw) < 3:
            return None
        value = int.from_bytes(raw, "little")
        last, kind, length = value & 1, (value >> 1) & 3, value >> 3
        offset += 3 + (1 if kind == 1 else length)  # a run-length block holds one byte whatever it stands for
        if last:
            return size, offset + (4 if checksum else 0)


def iter_range(path: Path, start: int, end: int | None = None) -> Iterator[bytes]:
    """Raw bytes `start` to `end` (exclusive) of the object file at `path`. Whole blocks before the range are skipped by
    their frame headers, never decoded; the caller verifies what it gets, as with any range."""
    with open(path, "rb") as fh:
        head = fh.read(HEADER_LEN)
        try:
            codec, stride, raw_len = parse_header(head)
            encoded = not is_raw_object(path)
        except CodecError:
            codec, stride, raw_len, encoded = CODEC_STORED, 1, os.fstat(fh.fileno()).st_size, False
        stop = raw_len if end is None else min(end, raw_len)
        start = min(max(0, start), stop)
        if start == stop:
            return
        if not encoded or codec == CODEC_STORED:
            fh.seek((HEADER_LEN if encoded else 0) + start)
            left = stop - start
            while left:
                block = fh.read(min(BLOCK, left))
                if not block:
                    raise CodecError("object is truncated")
                left -= len(block)
                yield block
            return
        at, position = HEADER_LEN, 0
        while position + BLOCK <= start:  # only frames that hold one whole block may be skipped
            span = _frame_span(fh, at)
            if span is None or span[0] != BLOCK:
                break
            position, at = position + BLOCK, at + span[1]
        fh.seek(at)
        reader = _zstd().ZstdDecompressor().stream_reader(fh, read_across_frames=True)
        try:
            while position < stop:
                want = min(BLOCK, raw_len - position)
                parts, got = [], 0
                while got < want:
                    piece = reader.read(want - got)
                    if not piece:
                        raise CodecError("compressed object is truncated")
                    parts.append(piece)
                    got += len(piece)
                block = ungroup(b"".join(parts), stride)
                part = block[max(0, start - position):stop - position]
                position += want
                if part:
                    yield part
        except _zstd().ZstdError as exc:
            raise CodecError(f"damaged compressed frame: {exc}") from None


def wrap_stored(src: BinaryIO, raw_len: int, dst: BinaryIO) -> None:
    """Raw bytes behind a stored header: how a raw object that happens to start with MAGIC is kept unambiguous."""
    dst.write(header(CODEC_STORED, 1, raw_len))
    while block := src.read(BLOCK):
        dst.write(block)


def starts_with_magic(path: Path) -> bool:
    try:
        with open(path, "rb") as fh:
            return fh.read(4) == MAGIC
    except OSError:
        return False


def is_raw_object(path: Path) -> bool:
    """True when `path` is a store object (`<hh>/<62 hex>`) whose bytes hash to its own id: raw, even if they look like
    avz1 (a committed file may itself be an avz1 blob, and downloads store it as it came)."""
    object_id = path.parent.name + path.name
    if len(object_id) != 64 or len(path.parent.name) != 2:
        return False
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            while block := fh.read(BLOCK):
                digest.update(block)
    except OSError:
        return False
    return digest.hexdigest() == object_id


def is_encoded(path: Path) -> bool:
    """True when `path` holds a well-formed avz1 object (header valid and, for a stored one, its length consistent)."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(HEADER_LEN)
        codec, _, raw_len = parse_header(head)
        if codec == CODEC_STORED and os.path.getsize(path) != HEADER_LEN + raw_len:
            return False
        return not is_raw_object(path)
    except (OSError, CodecError):
        return False


def decoded_size(path: Path) -> int | None:
    """Raw length declared by an avz1 object at `path`, or None when it is a plain file."""
    try:
        with open(path, "rb") as fh:
            declared = parse_header(fh.read(HEADER_LEN))[2]
    except (OSError, CodecError):
        return None
    return None if is_raw_object(path) else declared


def iter_decoded(fh: BinaryIO, max_raw: int | None = None) -> Iterator[bytes]:
    """Raw bytes of the avz1 object read from `fh`, in blocks. Produces exactly the declared length (a truncated frame,
    extra bytes, or a length above `max_raw` is a CodecError), so a hostile header cannot inflate past what it declared."""
    codec, stride, raw_len = parse_header(fh.read(HEADER_LEN))
    if max_raw is not None and raw_len > max_raw:
        raise CodecError("declared length exceeds the allowed size")
    remaining = raw_len
    if codec == CODEC_STORED:
        while remaining:
            block = fh.read(min(BLOCK, remaining))
            if not block:
                raise CodecError("stored object is truncated")
            remaining -= len(block)
            yield block
        if fh.read(1):
            raise CodecError("data after the end of the object")
        return
    reader = _zstd().ZstdDecompressor().stream_reader(fh, read_across_frames=True)
    try:
        while remaining:
            want = min(BLOCK, remaining)
            parts, got = [], 0
            while got < want:
                piece = reader.read(want - got)
                if not piece:
                    raise CodecError("compressed object is truncated")
                parts.append(piece)
                got += len(piece)
            remaining -= want
            yield ungroup(b"".join(parts), stride)
        if reader.read(1):
            raise CodecError("data after the end of the object")
    except _zstd().ZstdError as exc:
        raise CodecError(f"damaged compressed frame: {exc}") from None


def iter_object(path: Path, chunk: int = 1 << 20) -> Iterator[bytes]:
    """Raw bytes of the object file at `path`: decoded when it is avz1, read as is otherwise."""
    with open(path, "rb") as fh:
        head = fh.read(HEADER_LEN)
        try:
            parse_header(head)
            if is_raw_object(path):
                raise CodecError("raw bytes that look like a header")
        except CodecError:
            yield from _plain(head, fh, chunk)
            return
        fh.seek(0)
        yield from iter_decoded(fh)


def _plain(first: bytes, fh: BinaryIO, chunk: int) -> Iterator[bytes]:
    if first:
        yield first
    while block := fh.read(chunk):
        yield block


def compress_file(path: Path, *, force: bool = False) -> str:
    """Compresses one raw object file in place. Returns "compressed", "wrapped" (raw bytes that begin with the format's
    magic, kept unambiguous behind a stored header), or "skipped" (small, already encoded, incompressible, in use)."""
    try:
        size = path.stat().st_size
    except OSError:
        return "skipped"
    if size < 14:
        return "skipped"
    magic = starts_with_magic(path)
    if magic and not is_raw_object(path):
        return "skipped"  # already an avz1 object
    if size < MIN_SIZE and not magic:
        return "skipped"
    tmp = path.with_name(path.name + f".tmp.{secrets.token_hex(6)}")
    try:
        with open(path, "rb") as src:
            if magic:
                with open(tmp, "wb") as dst:
                    wrap_stored(src, size, dst)
                result = "wrapped"
            else:
                stride = pick_stride(src.read(SAMPLE))
                if stride is None and not force:
                    return "skipped"
                src.seek(0)
                with open(tmp, "wb") as dst:
                    written = encode_stream(src, size, dst, stride or 1)
                if written >= size:
                    return "skipped"
                result = "compressed"
        os.replace(tmp, path)  # atomic; a reader that still has the old file open keeps reading it
        return result
    except (OSError, ImportError):
        return "skipped"  # a Windows reader holding the file, a full disk, no zstandard: the raw object stays valid
    finally:
        tmp.unlink(missing_ok=True)
