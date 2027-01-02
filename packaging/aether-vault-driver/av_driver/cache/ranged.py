"""Reading a byte range of a large object by its blocks, using the object's checksum list (see `av_engine/blocklist.py`).

Only the 1 MiB blocks the range touches are fetched, and each is hashed and compared with the list before a byte is served. The
list itself is an object of the commit the caller resolved, so it is fetched and verified like any other piece. Without a list
the caller falls back to `ObjectService.read`, which needs the whole piece."""
from __future__ import annotations

import hashlib
import json

from av_driver.cache.memory import MemoryCache
from av_driver.cache.service import ObjectService
from av_driver.errors import DriverError
from av_driver.rules import blocks
from av_sdk.storage import ObjectSource, StorageError

# This many blocks from the start of a file mean it is being read through: the parallel download of the whole object is then
# several times faster than one request per block, and the blocks need not be kept in memory.
WHOLE_AFTER = 2


def parse_list(data: bytes, object_id: str, size: int) -> tuple[int, list[str]] | None:
    """(block size, hashes) when `data` is a well-formed list for exactly this object, else None."""
    try:
        doc = json.loads(data)
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(doc, dict) or doc.get("av_blocks") != 1 or doc.get("object") != object_id or doc.get("size") != size:
        return None
    block, hashes = doc.get("block"), doc.get("sha256")
    if not isinstance(block, int) or isinstance(block, bool) or block < 1 or not isinstance(hashes, list):
        return None
    if len(hashes) != len(blocks.layout(size, block)) or not all(isinstance(h, str) for h in hashes):
        return None
    return block, hashes


class RangedReader:
    def __init__(self, service: ObjectService, source: ObjectSource, memory: MemoryCache | None = None) -> None:
        self.service, self.source = service, source
        self.memory = memory if memory is not None else service.memory
        self._lists: dict[tuple[str, str], tuple[int, list[str]]] = {}
        self._start: dict[str, set[int]] = {}  # which of the first blocks of an object have been asked for

    def _read_through(self, object_id: str, first: int, last: int) -> bool:
        if first >= WHOLE_AFTER:
            return object_id in self._start and len(self._start[object_id]) == WHOLE_AFTER
        seen = self._start.setdefault(object_id, set())
        seen.update(range(first, min(last + 1, WHOLE_AFTER)))
        return len(seen) == WHOLE_AFTER

    def _list(self, object_id: str, size: int, list_digest: str, list_size: int) -> tuple[int, list[str]] | None:
        key = (object_id, list_digest)
        if key not in self._lists:
            with self.service.get(list_digest, list_size) as lease:
                parsed = parse_list(lease.path.read_bytes(), object_id, size)
            if parsed is None:
                return None
            self._lists[key] = parsed
        return self._lists[key]

    def stored_index(self, object_id: str, size: int, list_digest: str, name: str) -> object:
        """The index `name` ("archive" or "gguf") the committer stored in the object's list, unchecked, or None."""
        try:
            with self.service.get(list_digest, 0) as lease:
                doc = json.loads(lease.path.read_bytes())
        except (DriverError, StorageError, OSError, ValueError):  # a missing list is never an error
            return None
        if not isinstance(doc, dict) or doc.get("av_blocks") != 1 or doc.get("object") != object_id or doc.get("size") != size:
            return None
        return doc.get(name)

    def read(self, object_id: str, size: int, offset: int, length: int, list_digest: str | None = None, list_size: int = 0) -> bytes:
        """`length` bytes of the object from `offset`, cut at its end. Uses the cached whole object when this scope may read it,
        otherwise the blocks the range touches; with no usable list it needs the whole object."""
        offset = max(0, offset)
        length = max(0, min(length, size - offset))
        if length == 0:
            return b""
        if self.service.cache.may_read(self.service.scope, object_id) or list_digest is None:
            return self.service.read(object_id, size, offset, length)
        parsed = self._list(object_id, size, list_digest, list_size)
        if parsed is None:
            return self.service.read(object_id, size, offset, length)
        block, hashes = parsed
        layout = blocks.layout(size, block)
        first, last = offset // block, (offset + length - 1) // block
        if self._read_through(object_id, first, last):
            return self.service.read(object_id, size, offset, length)
        out = bytearray()
        for index in range(first, last + 1):
            start, count = layout[index]
            data = self._block(object_id, index, start, count, hashes)
            lo = max(offset, start) - start
            hi = min(offset + length, start + count) - start
            out += data[lo:hi]
        return bytes(out)

    def _block(self, object_id: str, index: int, start: int, count: int, hashes: list[str]) -> bytes:
        key = f"{object_id}:{index}"
        if self.memory is not None:
            cached = self.memory.get(key)
            if cached is not None:
                return cached
        data = self.service.engine.read_range(self.source, object_id, start, start + count)
        if len(data) != count or not blocks.serve_ok(hashes, index, hashlib.sha256(data).hexdigest()):
            raise DriverError("integrity_failed", f"block {index} of {object_id[:12]} does not match its checksum list")
        if self.memory is not None:
            self.memory.put(key, data)
        return data
