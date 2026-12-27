"""Sharded models and `.pt` checkpoints of a snapshot. Nothing is ever unpickled: a checkpoint's pickle is only read as a list
of instructions (`pickletools`), which runs no code."""
from __future__ import annotations

import io
import json
import pickletools
import posixpath
import zipfile
from dataclasses import dataclass

from av_driver.data.safetensors import open_tensors
from av_driver.data.tensorfile import Read, TensorFile, TensorInfo, entry_of
from av_driver.errors import DriverError
from av_sdk import storage

INDEX_SUFFIX = ".safetensors.index.json"
MAX_INDEX = 64 * 1024 * 1024
MAX_PICKLE = 64 * 1024 * 1024
MAX_MEMBERS = 100_000


@dataclass
class ShardedModel:
    """One model spread over several safetensors files, by its `*.safetensors.index.json`."""

    shards: dict[str, TensorFile]
    where: dict[str, str]  # tensor name -> shard path

    @property
    def tensors(self) -> dict[str, TensorInfo]:
        return {name: self.shards[shard].info(name) for name, shard in self.where.items()}

    def get_tensor(self, name: str) -> bytes:
        shard = self.where.get(name)
        if shard is None:
            raise DriverError("not_found", f"the model has no tensor '{name}'")
        return self.shards[shard].get_tensor(name)

    def pieces_for(self, prefix: str = "") -> dict[str, int]:
        out: dict[str, int] = {}
        for shard in self.shards.values():
            out.update(shard.pieces_for(prefix))
        return out


def open_sharded(snapshot: storage.Snapshot, index_path: str, read: Read) -> ShardedModel:
    entry = entry_of(snapshot, index_path)
    if not index_path.endswith(INDEX_SUFFIX) or entry.size > MAX_INDEX:
        raise DriverError("validation", f"'{index_path}' is not a safetensors index")
    try:
        weight_map = json.loads(TensorFile(entry, read).read_range(0, entry.size))["weight_map"]
        pairs = [(str(name), str(shard)) for name, shard in weight_map.items()]
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
        raise DriverError("integrity_failed", f"'{index_path}' is not a readable index: {exc}") from exc
    folder = posixpath.dirname(index_path)
    shards: dict[str, TensorFile] = {}
    where: dict[str, str] = {}
    for name, shard in pairs:
        if "/" in shard or "\\" in shard or shard in ("", ".", ".."):
            raise DriverError("integrity_failed", f"'{index_path}' names a shard outside its folder: {shard!r}")
        path = posixpath.join(folder, shard) if folder else shard
        if path not in shards:
            shards[path] = open_tensors(snapshot, path, read)
        if name not in shards[path].tensors:
            raise DriverError("integrity_failed", f"'{index_path}' says '{name}' is in '{shard}', which does not have it")
        where[name] = path
    return ShardedModel(shards, where)


class _Ranged(io.RawIOBase):
    """A file of the snapshot as `zipfile` wants it: only the ranges it asks for are fetched."""

    def __init__(self, file: TensorFile) -> None:
        self.file, self.at = file, 0

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.at

    def seek(self, offset: int, whence: int = 0) -> int:
        self.at = max(0, offset + (0, self.at, self.file.entry.size)[whence])
        return self.at

    def readinto(self, buffer: object) -> int:
        view = memoryview(buffer)  # type: ignore[arg-type]
        data = self.file.read_range(self.at, len(view))
        view[:len(data)] = data
        self.at += len(data)
        return len(data)


@dataclass(frozen=True)
class CheckpointInfo:
    format: str  # "torch-zip" or "legacy"
    records: tuple[tuple[str, int], ...] = ()  # (member, bytes): the stored tensors and the pickle
    names: tuple[str, ...] = ()  # strings of the pickle, which hold the state dict's keys
    globals: tuple[str, ...] = ()  # what loading it would import: worth reading before anyone unpickles it


def _pickle_facts(data: bytes) -> tuple[tuple[str, ...], tuple[str, ...]]:
    names: dict[str, None] = {}
    imports: dict[str, None] = {}
    recent: list[str] = []
    for opcode, argument, _position in pickletools.genops(data):
        if isinstance(argument, str) and opcode.name.endswith("UNICODE"):
            recent = [*recent[-1:], argument]
            names[argument] = None
        elif opcode.name == "GLOBAL":
            imports[str(argument).replace(" ", ".")] = None
        elif opcode.name == "STACK_GLOBAL" and len(recent) == 2:
            imports[".".join(recent)] = None
    return tuple(names), tuple(imports)


def checkpoint_info(snapshot: storage.Snapshot, path: str, read: Read) -> CheckpointInfo:
    entry = entry_of(snapshot, path)
    file = TensorFile(entry, read)
    if file.read_range(0, 4) != b"PK\x03\x04":
        return CheckpointInfo("legacy")
    try:
        with zipfile.ZipFile(io.BufferedReader(_Ranged(file), 1 << 20)) as archive:
            members = archive.infolist()
            if len(members) > MAX_MEMBERS:
                raise ValueError("too many members")
            pickled = next((m for m in members if m.filename.endswith("/data.pkl") or m.filename == "data.pkl"), None)
            names: tuple[str, ...] = ()
            imports: tuple[str, ...] = ()
            if pickled is not None:
                if pickled.file_size > MAX_PICKLE:
                    raise ValueError("the pickle is too large to list")
                names, imports = _pickle_facts(archive.read(pickled))
    except (zipfile.BadZipFile, ValueError, KeyError, IndexError, NotImplementedError, RuntimeError, OSError) as exc:
        raise DriverError("integrity_failed", f"'{path}' is not a readable checkpoint: {exc}") from exc
    return CheckpointInfo("torch-zip", tuple((m.filename, m.file_size) for m in members), names, imports)
