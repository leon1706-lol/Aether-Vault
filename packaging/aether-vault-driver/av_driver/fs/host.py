"""The adapter-neutral mount: names, attributes, listings and reads of one pinned snapshot, read-only.

An adapter (FUSE, Dokany, ProjFS) only translates its callbacks into these calls and the `DriverError` reasons into its own error
numbers. Every byte returned was verified by the cache layer first; nothing here ever serves another commit's data."""
from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Container, Iterator
from dataclasses import dataclass
from itertools import accumulate
from pathlib import Path
from typing import Any

from av_driver.cache.ranged import RangedReader
from av_driver.cache.service import ObjectService
from av_driver.core import safemode
from av_driver.errors import DriverError, as_driver_error
from av_driver.fs import archives, learn, provenance, why
from av_driver.fs.archives import Archives
from av_driver.fs.fastpath import FastPath
from av_driver.fs import programs
from av_driver.fs.readahead import ReadAhead
from av_driver.cache.hot import HotCopies
from av_driver.fs.passthrough import Passthrough
from av_driver.fs.receipts import Receipt
from av_driver.fs.mountindex import IndexTree
from av_driver.fs.tree import DIR, FILE, ROOT, Node, Tree
from av_driver.rules import fastpath, hotcopy, mountstate, readplan
from av_sdk.storage import FileEntry, Snapshot, StorageError

WRITE_FLAGS = 0o3 | 0o100 | 0o1000 | 0o2000  # O_WRONLY|O_RDWR, O_CREAT, O_TRUNC, O_APPEND (POSIX values)


_LAYOUTS: dict[int, tuple[tuple[Any, ...], list[int], list[int]]] = {}  # id(pieces) -> (pieces, sizes, starts)
_LAYOUTS_KEPT = 1024


def layout(pieces: tuple[Any, ...]) -> tuple[list[int], list[int]]:
    """The sizes of the pieces and where each begins; kept, because it is asked for at every read."""
    known = _LAYOUTS.get(id(pieces))
    if known is None or known[0] is not pieces:
        sizes = [p.size for p in pieces]
        if len(_LAYOUTS) >= _LAYOUTS_KEPT:
            _LAYOUTS.clear()
        known = _LAYOUTS[id(pieces)] = (pieces, sizes, [0, *accumulate(sizes)][:-1])
    return known[1], known[2]


def read_entry(entry: FileEntry, service: ObjectService, ranged: RangedReader | None, offset: int, length: int,
               touched: Callable[[int], None] | None = None, verified: Callable[[int, bool], None] | None = None) -> bytes:
    """`length` verified bytes of the file from `offset`, fetching only the pieces (or blocks) the range touches."""
    pieces = entry.pieces
    out: list[bytes] = []
    try:
        sizes, starts = layout(pieces)
        for index, start, count in readplan.plan_read(sizes, offset, length, starts):
            piece = pieces[index]
            if touched is not None:
                touched(index)
            listed = piece.blocks or (entry.blocks if len(pieces) == 1 else None)
            if ranged is not None and listed:
                out.append(ranged.read(piece.digest, piece.size, start, count, listed, 0))
                whole = False
            else:
                out.append(service.read(piece.digest, piece.size, start, count))
                whole = True
            if verified is not None:
                verified(index, whole)
    except StorageError as error:
        raise as_driver_error(error) from error
    return out[0] if len(out) == 1 else b"".join(out)  # one piece, the usual case, is not copied again


def read_entry_into(entry: FileEntry, service: ObjectService, ranged: RangedReader | None, offset: int, view: memoryview,
                    touched: Callable[[int], None] | None = None) -> int:
    """`read_entry` into the caller's memory. Returns how many bytes were written: fewer than asked only at the end."""
    pieces = entry.pieces
    done = 0
    try:
        sizes, starts = layout(pieces)
        for index, start, count in readplan.plan_read(sizes, offset, len(view), starts):
            piece = pieces[index]
            if touched is not None:
                touched(index)
            listed = piece.blocks or (entry.blocks if len(pieces) == 1 else None)
            into = view[done:done + count]
            if ranged is not None and listed and not service.cache.may_read(service.scope, piece.digest):
                data = ranged.read(piece.digest, piece.size, start, count, listed, 0)
                into[:len(data)] = data
                done += len(data)
            else:
                done += service.read_into(piece.digest, piece.size, start, into)
    except StorageError as error:
        raise as_driver_error(error) from error
    return done


@dataclass(frozen=True)
class Stat:
    ino: int
    kind: str
    size: int
    mode: int
    mtime: float
    nlink: int


MEMBER = 1 << 49  # inodes inside an archive shown as a folder
VIRTUAL = 1 << 48  # inodes of the unlisted `.av-provenance` folder: VIRTUAL | the inode of the folder or file they describe


class MountHost:
    writable = False
    shared = False  # readable by other users: set only for containers
    every_open = False  # `--guarantee strict`: nothing may be answered from the kernel's memory
    provenance_folder = True
    hot: HotCopies | None = None  # set in the Performance profile, or with `cache.hot_copies`
    fast: FastPath | None = None  # set by an adapter that has the compiled read path
    passthrough: Passthrough | None = None  # set by the Linux adapter when `wants_passthrough`
    wants_passthrough = False

    def __init__(self, snapshot: Snapshot, service: ObjectService, ranged: RangedReader | None = None,
                 on_idle: Callable[[], None] | None = None, tree: Tree | IndexTree | None = None) -> None:
        self.snapshot, self.service, self.ranged = snapshot, service, ranged
        self.receipt: Receipt | None = None
        self.trace: learn.Trace | None = None
        self.readahead: ReadAhead | None = None
        self.times: dict[str, why.FileTimes] = {}
        self.tree = tree if tree is not None else Tree.from_snapshot(snapshot)
        self.seen: dict[str, dict[tuple[int, str], tuple[bool, float]]] = {}
        self.served = 0
        self.archives: Archives | None = None  # set by `--archives`
        self._hot_read: dict[str, int] = {}  # bytes served of a layered file since it was last counted as read in full
        self._hot_copies: dict[str, Path | None] = {}  # file hash -> the copy built by this runtime (None while it is being built)
        self._members: dict[int, tuple[Node, FileEntry, tuple[str, ...]]] = {}
        self._member_ino: dict[tuple[str, tuple[str, ...]], int] = {}
        self._documents: dict[int, bytes] = {}
        self.state = mountstate.ACTIVE
        self._lock = threading.Lock()
        self._next = 0
        self._open: dict[int, int] = {}  # handle -> inode
        self._quiet: set[int] = set()
        self.openers: dict[int, int] = {}  # handle -> process id, where the adapter is told it
        self._scanners: set[int] = set()  # handles of previews and scans
        self._reader = threading.local()  # whether the read this thread is answering is one of theirs
        self._running = 0
        self._on_idle = on_idle

    # -- names and attributes -------------------------------------------------------------------------------------

    def lookup(self, parent: int, name: str) -> int:
        ino = self.tree.lookup(parent, name) if parent < VIRTUAL else None
        if ino is None:
            ino = self._inside(parent, name) if self.archives is not None and (parent < VIRTUAL or parent >= MEMBER) else None
        if ino is None and parent < MEMBER:
            ino = self._virtual(parent, name)
        if ino is None:
            raise DriverError("not_found", f"{name!r} is not in this version")
        return ino

    def _inside(self, parent: int, name: str) -> int | None:
        """`NAME.zip.contents` beside `NAME.zip`, and what is in it."""
        assert self.archives is not None
        if parent >= MEMBER:
            found = self._members.get(parent)
            if found is None:
                return None
            _node, entry, parts = found
            return self._member(entry, (*parts, name), parent) if name in self.archives.index(entry).folders.get(parts, ()) else None
        if not name.endswith(archives.FOLDER):
            return None
        target = self.tree.lookup(parent, name[:-len(archives.FOLDER)])
        node = None if target is None else self.tree.node(target)
        if node is None or node.entry is None or not archives.is_archive(node.entry.path):
            return None
        return self._member(node.entry, (), parent)

    def _member(self, entry: FileEntry, parts: tuple[str, ...], parent: int) -> int:
        assert self.archives is not None
        key = (entry.path, parts)
        ino = self._member_ino.get(key)
        if ino is None:
            ino = MEMBER | (len(self._member_ino) + 1)
            name = parts[-1] if parts else entry.path.rpartition("/")[2] + archives.FOLDER
            found = self.archives.index(entry).members.get(parts) if parts else None
            node = Node(ino, parent, name, DIR) if found is None else Node(ino, parent, name, FILE, found.size)
            self._members[ino], self._member_ino[key] = (node, entry, parts), ino
        return ino

    def _virtual(self, parent: int, name: str) -> int | None:
        """`.av-provenance/PATH.json`: found by name, never listed at the root, and never in place of a real entry."""
        if not self.provenance_folder:
            return None
        if parent == ROOT and name == provenance.FOLDER:
            return VIRTUAL | ROOT
        if parent < VIRTUAL:
            return None
        under = parent - VIRTUAL
        folder = self.tree.lookup(under, name)
        if folder is not None and self._kind_of(folder) == DIR:
            return VIRTUAL | folder
        described = self.tree.lookup(under, name[:-5]) if name.endswith(".json") else None
        if described is None or self._kind_of(described) != FILE:
            return None
        self._documents.pop(VIRTUAL | described, None)  # asked for again: written from what is known now
        return VIRTUAL | described

    def _kind_of(self, ino: int) -> str:
        node = self.tree.node(ino)
        return "" if node is None else node.kind

    def provenance_stream(self, ino: int) -> int:
        """The virtual file describing the file `ino` (Windows: the stream `FILE:av.provenance`)."""
        if not self.provenance_folder or self._kind_of(ino) != FILE:
            raise DriverError("not_found", "no provenance for this entry")
        self._documents.pop(VIRTUAL | ino, None)
        return VIRTUAL | ino

    def provenance_of(self, ino: int) -> dict[str, Any]:
        node = self.node(ino)
        if node is None or node.entry is None:
            raise DriverError("not_found", "not a file of this version")
        return provenance.document(self._commit_of(ino), node.entry, self.seen.get(node.entry.path, {}))

    def _virtual_node(self, ino: int) -> Node | None:
        real = self.tree.node(ino - VIRTUAL)
        if real is None:
            return None
        if real.kind == DIR:
            name = provenance.FOLDER if real.ino == ROOT else real.name
            return Node(ino, ROOT, name, DIR)
        document = self._documents.get(ino)
        if document is None:
            document = self._documents[ino] = json.dumps(self.provenance_of(real.ino), indent=2).encode()
        return Node(ino, VIRTUAL | real.parent, real.name + ".json", FILE, len(document))

    def node(self, ino: int) -> Node | None:
        if ino < VIRTUAL:
            return self.tree.node(ino)
        if ino >= MEMBER:
            found = self._members.get(ino)
            return None if found is None else found[0]
        return self._virtual_node(ino)

    def total_size(self) -> int:
        """The bytes this mount shows, for the volume's size."""
        return self.tree.total_size()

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
        node = self.node(ino)
        if node is None or node.kind != DIR:
            raise DriverError("not_found", "not a folder of this version")
        if ino >= MEMBER:
            assert self.archives is not None
            _node, entry, parts = self._members[ino]
            index = self.archives.index(entry)
            listed = [(name, self._member(entry, (*parts, name), ino), FILE if (*parts, name) in index.members else DIR)
                      for name in sorted(index.folders.get(parts, ()))]
            return listed[offset:offset + count]
        if ino >= VIRTUAL:
            entries = self.tree.readdir(ino - VIRTUAL)
            return [(name if kind == DIR else name + ".json", VIRTUAL | child, kind)
                    for name, child, kind in entries][offset:offset + count]
        if self.archives is None:
            return self.tree.readdir(ino, offset, count)
        entries = self.tree.readdir(ino)
        for name, _child, kind in list(entries):
            folder = name + archives.FOLDER
            if kind == FILE and archives.is_archive(name) and self.tree.lookup(ino, folder) is None:
                entries.append((folder, self._lazy_folder(ino, name), DIR))
        return sorted(entries)[offset:offset + count]

    def _lazy_folder(self, parent: int, name: str) -> int:
        """The inode of an archive's folder, listed without reading the archive."""
        node = self.tree.node(self.tree.lookup(parent, name) or 0)
        assert node is not None and node.entry is not None
        return self._member(node.entry, (), parent)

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
            self.openers.pop(handle, None)
            self._scanners.discard(handle)

    def quiesce(self, handle: int) -> None:
        """The program closed its file but the system may still write through the handle (Windows lazy writer): it stays usable and
        no longer counts as an open file."""
        with self._lock:
            self._quiet.add(handle)

    def opened_by(self, handle: int, pid: int) -> None:
        if pid > 0:
            self.openers[handle] = pid
            if programs.is_scanner(pid):
                self._scanners.add(handle)

    def note_reader(self, handle: int) -> None:
        self._reader.scanner = handle in self._scanners

    def _fetches_ahead(self, entry: FileEntry) -> bool:
        return self.readahead is not None and not (entry.size > programs.PREVIEW_LIMIT and getattr(self._reader, "scanner", False))

    def open_programs(self) -> list[int]:
        """The processes that hold a file open now."""
        with self._lock:
            return sorted({self.openers[h] for h in set(self._open) - self._quiet if h in self.openers})

    def open_count(self) -> int:
        with self._lock:
            return len(set(self._open) - self._quiet)

    # -- the compiled read path ------------------------------------------------------------------------------------

    def fast_entry(self, handle: int) -> FileEntry | None:
        """The file of `handle` when its reads may be answered without Python (`rules/fastpath.may_arm`)."""
        ino = self._open.get(handle)
        if ino is None:
            return None
        plain = ino < MEMBER and not (self.provenance_folder and ino >= VIRTUAL)
        node = self.node(ino) if plain else None
        entry = None if node is None else node.entry
        if not fastpath.may_arm(self.writable, self.every_open, self.service.cache.verify == "always", safemode.active(),
                                entry is not None, mountstate.may_start_read(self.state)):
            return None
        return entry

    def fast_pieces(self, entry: FileEntry, offset: int, length: int, have: Container[int],
                    room: int) -> Iterator[tuple[int, int, Any]]:
        """(start, size, lease) of the pieces a read touched that are whole in the cache and this mount may read."""
        for piece in entry.pieces:
            if room <= 0 or piece.offset >= offset + length:
                return
            if piece.offset + piece.size <= offset or piece.offset in have or not piece.size:
                continue
            lease = self.service.cache.open(self.service.scope, piece.digest)
            if lease is not None:
                room -= 1
                yield piece.offset, piece.size, lease

    def fast_inode(self, handle: int) -> int | None:
        return self._open.get(handle)

    def handed_over(self, handle: int) -> None:
        """The kernel reads this file itself from now on. No read of it is seen, so all of it is listed: in the receipt, for
        learned loading and as verified (handing over opened the cached piece, which checks it)."""
        ino = self._open.get(handle)
        node = None if ino is None else self.node(ino)
        if ino is None or node is None or node.entry is None:
            return
        entry = node.entry
        if self.trace is not None:
            self.trace.note(entry, 0)
        self.seen.setdefault(entry.path, {}).setdefault((0, entry.pieces[0].digest), (True, time.time()))
        if self.receipt is not None:
            self.receipt.note(self._commit_of(ino), entry, 0, entry.size)

    def fast_account(self, handle: int, ranges: list[tuple[int, int]]) -> None:
        """What the compiled side served, for the totals, the receipt and read-ahead."""
        ino = self._open.get(handle)
        node = None if ino is None else self.node(ino)
        if ino is None or node is None or node.entry is None:
            return
        for offset, length in ranges:
            self.served += length
            if self.receipt is not None:
                self.receipt.note(self._commit_of(ino), node.entry, offset, length)
            self.note_reader(handle)
            if self._fetches_ahead(node.entry):
                assert self.readahead is not None
                self.readahead.observe(node.entry, offset, length)

    def read(self, handle: int, offset: int, length: int) -> bytes:
        with self._lock:
            ino = self._open.get(handle)
            if ino is None or not mountstate.may_start_read(self.state):
                raise DriverError("switched_off" if ino is not None else "not_found", "this handle is closed or the mount is going away")
            self._running += 1
        self.note_reader(handle)
        try:
            node = self.node(ino)
            if ino >= MEMBER and ino in self._members:
                assert self.archives is not None
                _node, archived, parts = self._members[ino]
                member = self.archives.index(archived).members[parts]
                data = self.archives.read(archived, member, max(0, offset), max(0, length))
                self.served += len(data)
                if self.receipt is not None and data:  # the part of the archive this member lies in
                    self.receipt.note(self.snapshot.commit, archived, member.start, member.stored)
                return data
            if self.provenance_folder and ino >= VIRTUAL:
                return self._documents[ino][max(0, offset):max(0, offset) + max(0, length)]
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
        def verified(index: int, whole: bool) -> None:
            key = (index, entry.pieces[index].digest)
            found = self.seen.setdefault(entry.path, {})
            if key not in found or (whole and not found[key][0]):
                found[key] = (whole, time.time())

        out = self._read_hot(entry, offset, length)
        if out is None:
            out = read_entry(entry, self.service, self.ranged, offset, length,
                             None if trace is None else lambda index: trace.note(entry, index), verified)
            if self.hot is not None and len(entry.pieces) > 1:
                self._count_for_hot_copy(entry, len(out))
        self.times.setdefault(entry.path, why.FileTimes()).note(started, time.perf_counter(), len(out))
        self.served += len(out)
        if self._fetches_ahead(entry):
            assert self.readahead is not None
            self.readahead.observe(entry, offset, len(out))
        return out

    def _read_hot(self, entry: FileEntry, offset: int, length: int) -> bytes | None:
        """The range from the file's hot copy, or None when there is none."""
        if self.hot is None:
            return None
        copy = self._hot_copies.get(entry.hash)
        if copy is None:
            return None
        lease = self.service.cache.open(self.service.scope, entry.pieces[0].digest)  # the right to read can end at any time
        if lease is None:
            return None
        with lease:
            try:
                with open(copy, "rb") as source:
                    source.seek(offset)
                    return source.read(min(length, entry.size - offset))
            except OSError:  # cleared away: read the pieces again
                self._hot_copies.pop(entry.hash, None)
                return None

    def _count_for_hot_copy(self, entry: FileEntry, served: int) -> None:
        assert self.hot is not None
        with self._lock:
            total = self._hot_read.get(entry.hash, 0) + served
            self._hot_read[entry.hash] = total % entry.size
            if total < entry.size or entry.hash in self._hot_copies or not hotcopy.wanted(True, self.hot.note_full_read(entry.hash)):
                return
            self._hot_copies[entry.hash] = None
        threading.Thread(target=self._build_hot_copy, args=(entry,), name="av-driver-hot", daemon=True).start()

    def _build_hot_copy(self, entry: FileEntry) -> None:
        assert self.hot is not None
        try:
            (self.hot.dir / entry.hash).unlink(missing_ok=True)  # an older copy is made again, so that it is checked again
            copy = self.hot.build(entry.hash, [(p.digest, p.size) for p in entry.pieces])
        except (OSError, DriverError):
            copy = None
        if copy is None:
            self._hot_copies.pop(entry.hash, None)
        else:
            self._hot_copies[entry.hash] = copy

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
            state = self.state
        if self.fast is not None:  # after unmount no read starts, on either path
            self.fast.stop()
        return state

    def finish_unmount(self, deadline_passed: bool = False) -> int:
        with self._lock:
            self.state, _left = mountstate.finish_unmount(self.state, self._running, deadline_passed)
            return self.state
