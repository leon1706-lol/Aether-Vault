"""A model file of a pinned snapshot, seen as named tensors. Nothing is converted: a tensor is a byte range of the file, and
reading it fetches and verifies only the pieces that range touches."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from av_driver.errors import DriverError
from av_driver.rules import readplan, tensorview
from av_sdk import storage

Read = Callable[[str, int, int, int], bytes]  # (digest, piece size, offset in the piece, length), as `ObjectService.read`
ReadInto = Callable[[str, int, int, memoryview], int]  # the same into memory of the caller, as `ObjectService.read_into`


@dataclass(frozen=True)
class TensorInfo:
    name: str
    dtype: str
    shape: tuple[int, ...]
    offset: int  # in the file
    size: int  # bytes; for a type of unknown size this is the room up to the next tensor
    exact: bool = True


@dataclass
class TensorFile:
    entry: storage.FileEntry
    read: Read
    tensors: dict[str, TensorInfo] = field(default_factory=dict)
    metadata: dict[str, str] = field(default_factory=dict)
    into: ReadInto | None = None

    def fill(self, offset: int, view: memoryview) -> None:
        """The file from `offset` written into `view`, without a copy where the reader can do that."""
        if self.into is None:
            view[:] = self.read_range(offset, len(view))
            return
        pieces = self.entry.pieces
        done = 0
        for i, start, count in readplan.plan_read([p.size for p in pieces], offset, len(view)):
            done += self.into(pieces[i].digest, pieces[i].size, start, view[done:done + count])
        if done != len(view):
            raise DriverError("integrity_failed", f"'{self.entry.path}' ended before its pieces said it would")

    def read_range(self, offset: int, length: int) -> bytes:
        pieces = self.entry.pieces
        parts = [self.read(pieces[i].digest, pieces[i].size, start, count)
                 for i, start, count in readplan.plan_read([p.size for p in pieces], offset, length)]
        data = b"".join(parts)
        if len(data) != max(0, min(length, self.entry.size - offset)):
            raise DriverError("integrity_failed", f"'{self.entry.path}' ended before its pieces said it would")
        return data

    def info(self, name: str) -> TensorInfo:
        found = self.tensors.get(name)
        if found is None:
            raise DriverError("not_found", f"'{self.entry.path}' has no tensor '{name}'")
        return found

    def get_tensor(self, name: str) -> bytes:
        info = self.info(name)
        if not info.exact:
            raise DriverError("validation", f"tensor '{name}' has the type {info.dtype}, whose size is unknown: it is listed only")
        return self.read_range(info.offset, info.size)

    def get_slice(self, name: str, start: int, stop: int) -> bytes:
        """Rows `start`..`stop` along the first dimension. The whole tensor is fetched and verified, then cut."""
        info = self.info(name)
        if not info.shape or not 0 <= start <= stop <= info.shape[0]:
            raise DriverError("validation", f"rows {start}..{stop} are not inside tensor '{name}' of shape {list(info.shape)}")
        row = info.size // info.shape[0] if info.shape[0] else 0
        return self.get_tensor(name)[start * row:stop * row]

    def pieces_for(self, prefix: str = "") -> dict[str, int]:
        """The pieces holding the tensors whose names start with `prefix`, to warm them ahead: `ObjectService.warm`."""
        out: dict[str, int] = {}
        for info in self.tensors.values():
            if not info.name.startswith(prefix):
                continue
            end = info.offset + info.size
            out.update({p.digest: p.size for p in self.entry.pieces if p.offset < end and info.offset < p.offset + p.size})
        return out

    def check(self, data_start: int, rows: list[tuple[TensorInfo, int]]) -> None:
        """Refuses a tensor list that does not fit the file; `rows` pairs each tensor with its type width (0 = unknown)."""
        problem = tensorview.problem(data_start, self.entry.size,
                                     [(i.offset - data_start, i.offset - data_start + i.size, i.size // w if w else 0, w)
                                      for i, w in rows])
        if problem:
            raise DriverError("integrity_failed", f"'{self.entry.path}' has a tensor list that does not fit the file: {problem}")


def entry_of(snapshot: storage.Snapshot, path: str) -> storage.FileEntry:
    entry = snapshot.entry(path)
    if entry is None:
        raise DriverError("not_found", f"'{path}' is not in commit {snapshot.commit[:12]}")
    return entry
