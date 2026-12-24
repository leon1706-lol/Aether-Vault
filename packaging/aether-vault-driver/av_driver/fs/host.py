"""The adapter-neutral mount: names, attributes, listings and reads of one pinned snapshot, read-only.

An adapter (FUSE, Dokany, ProjFS) only translates its callbacks into these calls and the `DriverError` reasons into its own error
numbers. Every byte returned was verified by the cache layer first; nothing here ever serves another commit's data."""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from av_driver.cache.ranged import RangedReader
from av_driver.cache.service import ObjectService
from av_driver.errors import DriverError, as_driver_error
from av_driver.fs import learn, why
from av_driver.fs.receipts import Receipt
from av_driver.fs.tree import DIR, FILE, Node, Tree
from av_driver.rules import mountstate, readplan
from av_sdk.storage import FileEntry, Snapshot, StorageError

WRITE_FLAGS = 0o3 | 0o100 | 0o1000 | 0o2000  # O_WRONLY|O_RDWR, O_CREAT, O_TRUNC, O_APPEND (POSIX values)


def read_entry(entry: FileEntry, service: ObjectService, ranged: RangedReader | None, offset: int, length: int,
               touched: Callable[[int], None] | None = None) -> bytes:
    """`length` verified bytes of the file from `offset`, fetching only the pieces (or blocks) the range touches."""
    pieces = entry.pieces
    out = bytearray()
    try:
        for index, start, count in readplan.plan_read([p.size for p in pieces], offset, length):
            piece = pieces[index]
            if touched is not None:
                touched(index)
            if ranged is not None and len(pieces) == 1 and entry.blocks:
                out += ranged.read(piece.digest, piece.size, start, count, entry.blocks, 0)
            else:
                out += service.read(piece.digest, piece.size, start, count)
    except StorageError as error:
        raise as_driver_error(error) from error
    return bytes(out)


@dataclass(frozen=True)
class Stat:
    ino: int
    kind: str
    size: int
    mode: int
    mtime: float
    nlink: int


class MountHost:
    writable = False

    def __init__(self, snapshot: Snapshot, service: ObjectService, ranged: RangedReader | None = None,
                 on_idle: Callable[[], None] | None = None) -> None:
        self.snapshot, self.service, self.ranged = snapshot, service, ranged
        self.receipt: Receipt | None = None
        self.trace: learn.Trace | None = None
        self.times: dict[str, why.FileTimes] = {}
        self.tree = Tree.from_snapshot(snapshot)
        self.state = mountstate.ACTIVE
        self._lock = threading.Lock()
        self._next = 0
        self._open: dict[int, int] = {}  # handle -> inode
        self._quiet: set[int] = set()
        self._running = 0
        self._on_idle = on_idle

    # -- names and attributes -------------------------------------------------------------------------------------

    def lookup(self, parent: int, name: str) -> int:
        ino = self.tree.lookup(parent, name)
        if ino is None:
            raise DriverError("not_found", f"{name!r} is not in this version")
        return ino

    def node(self, ino: int) -> Node | None:
        return self.tree.node(ino)

    def total_size(self) -> int:
        """The bytes this mount shows, for the volume's size."""
        return sum(n.size for n in self.tree._nodes.values())

    def entry_count(self) -> int:
        return len(self.tree)

    def getattr(self, ino: int) -> Stat:
        node = self.node(ino)
        if node is None:
            raise DriverError("not_found", "no such entry")
        if node.kind == DIR:
            return Stat(ino, DIR, 0, 0o555, self.tree.timestamp, 2)
        return Stat(ino, FILE, node.size, 0o444, self.tree.timestamp, 1)

    def readdir(self, ino: int, offset: int = 0, count: int = 1 << 30) -> list[tuple[str, int, str]]:
        node = self.tree.node(ino)
        if node is None or node.kind != DIR:
            raise DriverError("not_found", "not a folder of this version")
        return self.tree.readdir(ino, offset, count)

    # -- opening and reading --------------------------------------------------------------------------------------

    def open(self, ino: int, flags: int = 0) -> int:
        node = self.node(ino)
        if node is None:
            raise DriverError("not_found", "no such entry")
        if flags & WRITE_FLAGS:
            raise DriverError("read_only", "this version is read-only")
        if node.kind != FILE:
            raise DriverError("not_found", "not a file")
        with self._lock:
            if not mountstate.may_start_read(self.state):
                raise DriverError("switched_off", "this mount is being unmounted")
            self._next += 1
            self._open[self._next] = ino
            return self._next

    def release(self, handle: int) -> None:
        with self._lock:
            self._quiet.discard(handle)
            self._open.pop(handle, None)

    def quiesce(self, handle: int) -> None:
        """The program closed its file but the system may still write through the handle (Windows lazy writer): it stays usable and
        no longer counts as an open file."""
        with self._lock:
            self._quiet.add(handle)

    def open_count(self) -> int:
        with self._lock:
            return len(set(self._open) - self._quiet)

    def read(self, handle: int, offset: int, length: int) -> bytes:
        with self._lock:
            ino = self._open.get(handle)
            if ino is None or not mountstate.may_start_read(self.state):
                raise DriverError("switched_off" if ino is not None else "not_found", "this handle is closed or the mount is going away")
            self._running += 1
        try:
            node = self.node(ino)
            assert node is not None and node.entry is not None
            data = self._read(node.entry, max(0, offset), max(0, length))
            if self.receipt is not None:
                self.receipt.note(self._commit_of(ino), node.entry, max(0, offset), len(data))
            return data
        finally:
            with self._lock:
                self._running -= 1
                idle = self._running == 0
            if idle and self._on_idle is not None:
                self._on_idle()

    def _commit_of(self, ino: int) -> str:
        return self.snapshot.commit

    def _read(self, entry: FileEntry, offset: int, length: int) -> bytes:
        if offset >= entry.size or length == 0:
            return b""
        started = time.perf_counter()
        trace = self.trace
        out = read_entry(entry, self.service, self.ranged, offset, length,
                         None if trace is None else lambda index: trace.note(entry, index))
        self.times.setdefault(entry.path, why.FileTimes()).note(started, time.perf_counter(), len(out))
        return out

    # -- writing: refused on a plain mount, implemented by the overlay -----------------------------------------------

    def create(self, parent: int, name: str, mode: int = 0o644) -> int:
        raise DriverError("read_only", "this version is read-only")

    def write(self, handle: int, offset: int, data: bytes) -> int:
        raise DriverError("read_only", "this version is read-only")

    def truncate(self, ino: int, size: int) -> None:
        raise DriverError("read_only", "this version is read-only")

    def fsync(self, handle: int) -> None:
        raise DriverError("read_only", "this version is read-only")

    def unlink(self, parent: int, name: str) -> None:
        raise DriverError("read_only", "this version is read-only")

    def mkdir(self, parent: int, name: str) -> int:
        raise DriverError("read_only", "this version is read-only")

    def rmdir(self, parent: int, name: str) -> None:
        raise DriverError("read_only", "this version is read-only")

    def rename(self, parent: int, name: str, new_parent: int, new_name: str) -> None:
        raise DriverError("read_only", "this version is read-only")

    def chmod(self, ino: int, mode: int) -> None:
        raise DriverError("read_only", "this version is read-only")

    # -- going away -----------------------------------------------------------------------------------------------

    def unmount(self, *, dirty: bool = False, discard: bool = False, deadline_passed: bool = False) -> int:
        """Stops new reads; the state ends as unmounted once no read runs (or the deadline passed). A dirty overlay is the
        caller's to resolve first (`discard`)."""
        with self._lock:
            self.state = mountstate.begin_unmount(self.state, dirty, discard)
            if self.state == mountstate.ACTIVE:
                raise DriverError("mount_failed", "the overlay holds changes: commit or discard them first")
            self.state, _left = mountstate.finish_unmount(self.state, self._running, deadline_passed)
            return self.state

    def finish_unmount(self, deadline_passed: bool = False) -> int:
        with self._lock:
            self.state, _left = mountstate.finish_unmount(self.state, self._running, deadline_passed)
            return self.state
