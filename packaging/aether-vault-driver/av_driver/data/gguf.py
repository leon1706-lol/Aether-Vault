"""Tensor list, types and shapes of a GGUF file from its header alone."""
from __future__ import annotations

from collections.abc import Callable

from av_driver.data.tensorfile import Read, TensorFile, TensorInfo, entry_of
from av_driver.errors import DriverError
from av_sdk import storage

FIRST_READ = 1 << 20
MAX_HEADER = 256 * 1024 * 1024  # vocabularies make GGUF headers far larger than safetensors ones


def from_stored(index: object) -> tuple[int, list] | None:
    """(data start, rows as `storage.gguf_tensors` gives them) of a stored tensor index, or None when anything in it is not as
    it should be: the header is then read instead."""
    if not (isinstance(index, list) and len(index) == 2 and type(index[0]) is int and isinstance(index[1], list)):
        return None
    found = []
    for row in index[1]:
        if not (isinstance(row, list) and len(row) == 4 and isinstance(row[0], str) and isinstance(row[2], list)):
            return None
        name, kind, shape, offset = row
        if len(shape) > 4 or not all(type(n) is int and n >= 0 for n in (kind, offset, *shape)):
            return None
        found.append((name, storage.gguf_type_name(kind), tuple(shape), offset, storage.gguf_data_bytes(kind, shape)))
    return index[0], found


def open_gguf(snapshot: storage.Snapshot, path: str, read: Read, stored: Callable[[storage.FileEntry], object] | None = None) -> TensorFile:
    """`stored` gives the tensor index of the file's checksum list, when the commit has one."""
    entry = entry_of(snapshot, path)
    file = TensorFile(entry, read)
    indexed = from_stored(stored(entry)) if stored is not None and entry.blocks else None
    try:
        if indexed is not None:
            data_start, found = indexed
        elif entry.kind == "layered":
            data_start, found = storage.gguf_tensors(file.read_range(0, entry.pieces[0].size))
        else:  # an unsplit file: read the start, and twice as much while the header goes on
            length = FIRST_READ
            while True:
                try:
                    data_start, found = storage.gguf_tensors(file.read_range(0, length))
                    break
                except storage.StorageError:
                    if length >= min(entry.size, MAX_HEADER):
                        raise
                    length *= 2
    except storage.StorageError as exc:
        raise DriverError("integrity_failed", f"'{path}' is not a readable GGUF file: {exc.message}") from exc
    offsets = sorted(offset for _name, _kind, _shape, offset, _bytes in found) + [entry.size]
    rows = []
    for name, dtype, shape, offset, size in found:
        if size is None:  # the room up to the next tensor, padding included
            size = next((o for o in offsets if o > offset), offset) - offset
            rows.append((TensorInfo(name, dtype, shape, offset, size, False), 0))
        else:
            rows.append((TensorInfo(name, dtype, shape, offset, size), 1 if size else 0))
    if len({info.name for info, _width in rows}) != len(rows):
        raise DriverError("integrity_failed", f"'{path}' names a tensor twice")
    file.check(data_start, rows)
    file.tensors = {info.name: info for info, _width in rows}
    return file
