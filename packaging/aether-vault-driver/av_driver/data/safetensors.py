"""Tensor list, types, shapes and metadata of a safetensors file from its header alone."""
from __future__ import annotations

import json
import struct
from typing import Any

from av_driver.data.tensorfile import Read, TensorFile, TensorInfo, entry_of
from av_driver.errors import DriverError
from av_sdk import storage

MAX_HEADER = 100 * 1024 * 1024
WIDTHS = {"BOOL": 1, "U8": 1, "I8": 1, "I16": 2, "U16": 2, "F16": 2, "BF16": 2, "I32": 4, "U32": 4, "F32": 4, "I64": 8, "U64": 8,
          "F64": 8}


def _broken(entry: storage.FileEntry, why: str) -> DriverError:
    return DriverError("integrity_failed", f"'{entry.path}' is not a readable safetensors file: {why}")


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out = dict(pairs)
    if len(out) != len(pairs):
        raise ValueError("a name appears twice")
    return out


def _count(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def open_tensors(snapshot: storage.Snapshot, path: str, read: Read) -> TensorFile:
    entry = entry_of(snapshot, path)
    file = TensorFile(entry, read)
    if entry.size < 8:
        raise _broken(entry, "it is shorter than a header")
    (length,) = struct.unpack("<Q", file.read_range(0, 8))
    if length > MAX_HEADER or length > entry.size - 8:
        raise _broken(entry, f"the header claims {length} bytes")
    data_start = 8 + length
    try:
        header = json.loads(file.read_range(8, length).decode("utf-8"), object_pairs_hook=_unique)
        file.metadata = dict(header.pop("__metadata__", {}) or {})
        rows = []
        for name, value in header.items():
            dtype, shape, (begin, end) = value["dtype"], value["shape"], value["data_offsets"]
            if not (isinstance(dtype, str) and all(map(_count, shape)) and _count(begin) and _count(end) and begin <= end):
                raise ValueError(f"tensor '{name}' is described wrongly")
            elements = 1
            for dim in shape:
                elements *= dim
            width = WIDTHS.get(dtype, 0)
            if width and end - begin != elements * width:
                raise ValueError(f"tensor '{name}' does not have the length of its shape")
            rows.append((TensorInfo(name, dtype, tuple(shape), data_start + begin, end - begin, width > 0), width))
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
        raise _broken(entry, str(exc)) from exc
    file.check(data_start, rows)
    file.tensors = {info.name: info for info, _width in rows}
    if entry.kind == "layered" and sorted((p.name, p.offset, p.size) for p in entry.pieces[1:]) != sorted(
            (i.name, i.offset, i.size) for i in file.tensors.values()):
        raise _broken(entry, "its stored layers are not the tensors the header describes")
    return file
