"""A read-only mount whose open files are kept by the compiled core, so that compiled adapters open, list and close without
the interpreter. Everything that decides stays in `MountHost`."""
from __future__ import annotations

from typing import Any

from av_driver.core import nativecore
from av_driver.errors import DriverError
from av_driver.fs import mountindex, programs
from av_driver.fs.host import WRITE_FLAGS, MountHost
from av_driver.fs.overlay import Overlay
from av_driver.fs.tree import FILE, ROOT, Tree

SMALL = 5000  # files: up to here the index is built before serving (milliseconds); above, the first mount goes without


def plain_host(snapshot: Any, service: Any, ranged: Any, tree: Any, build: bool) -> MountHost:
    """The host of a read-only mount of one version: a `NativeHost` where the compiled core has an index to read, built here
    for a small version when `build` allows it. `tree` is the index's tree, or None for a version read from its commit."""
    core = nativecore.core()
    if core is not None and tree is None and build and len(snapshot.files) <= SMALL:
        made = Tree.from_snapshot(snapshot)
        try:
            tree = mountindex.MountIndex(mountindex.build(snapshot, made), snapshot.commit, check_payload=False).tree()
        except ValueError:  # something the format cannot hold
            tree = made
    data = None if core is None else getattr(tree, "compiled_data", None)
    if data is None:
        return MountHost(snapshot, service, ranged, tree=tree)
    return NativeHost(core, data, snapshot, service, ranged, tree=tree)


def index_tree(snapshot: Any) -> mountindex.IndexTree | None:
    """An index of a small version, built in memory; None where there is no compiled core or the version is large."""
    if nativecore.core() is None or len(snapshot.files) > SMALL:
        return None
    try:
        data = mountindex.build(snapshot, Tree.from_snapshot(snapshot))
    except ValueError:
        return None
    return mountindex.MountIndex(data, snapshot.commit, check_payload=False).tree()


class NativeOverlay(Overlay):
    """A writable folder whose unchanged entries a compiled adapter describes from the index. Every name that changes is
    told to the compiled table; anything that replaces the whole view gives the index up."""

    _watching = False
    compiled_mount = 0  # the number an adapter took in the compiled core, where the read path has none

    def __init__(self, core: Any, tree: mountindex.IndexTree, *args: Any, **kwargs: Any) -> None:
        self.table = core.HostTable()
        self.index, self.base_tree = tree.compiled_data, tree
        self._above = len(tree)  # numbers past the index's, for names the version does not have
        super().__init__(*args, **kwargs)

    @property
    def state(self) -> int:
        return int(self.table.state)

    @state.setter
    def state(self, value: int) -> None:
        self.table.state = value

    def _reset_view(self, snapshot: Any) -> None:
        first = not hasattr(self, "view")
        self._watching = False
        super()._reset_view(snapshot)
        if not first:  # another base: the index no longer describes it
            self.table.forget()
        self._watching = True

    def _load_state(self, state: dict[str, Any]) -> None:
        self.table.forget()  # names can be gone without any of them being touched one by one
        super()._load_state(state)

    def _link(self, path: str) -> None:
        super()._link(path)
        if self._watching:
            self.table.changed(path)

    def _unlink_name(self, path: str) -> None:
        super()._unlink_name(path)
        if self._watching:
            self.table.changed(path)

    def _apply(self, op: dict[str, Any]) -> None:
        super()._apply(op)
        if op["t"] == "chmod" and self._watching:  # no name moved, but its attributes did
            self.table.changed(op["path"])

    def _ino_for(self, path: str) -> int:
        """A name the version has keeps the index's number, so a file's number does not move when Python takes over."""
        with self._oplock:
            ino = self._ino.get(path)
            if ino is None:
                ino = self._base_ino(path)
                if ino is None or ino in self._path:
                    self._above += 1  # nothing else hands out numbers past the index's, so it is free
                    ino = self._above
                self._ino[path], self._path[ino] = ino, path
            return ino

    def _base_ino(self, path: str) -> int | None:
        ino: int | None = ROOT
        for part in path.split("/"):
            ino = None if ino is None else self.base_tree.lookup(ino, part)
        return ino


class Handles:
    """The handle -> inode view of the compiled table. A compiled adapter uses the handle as the file's context number."""

    def __init__(self, table: Any) -> None:
        self.table = table

    def get(self, handle: int, default: int | None = None) -> int | None:
        found = self.table.ino(handle) if handle > 0 else None
        return default if found is None else found


class Contexts(Handles):
    """Context number -> handle for an adapter: the same number. Releasing the handle is what forgets it."""

    def get(self, context: int, default: int | None = None) -> int | None:
        return default if super().get(context) is None else context

    pop = get


class NativeHost(MountHost):
    writable = False
    compiled_mount = 0  # the number an adapter took in the compiled core, where the read path has none

    def __init__(self, core: Any, index: Any, *args: Any, **kwargs: Any) -> None:
        self.table = core.HostTable()  # before the base class sets `state`
        super().__init__(*args, **kwargs)
        self.index = index  # the bytes of the mount index, which the compiled adapter reads itself
        self._open = Handles(self.table)  # type: ignore[assignment]
        self._scans: dict[int, bool] = {}  # handle -> whether a preview or a scan holds it
        self.contexts = Contexts(self.table)

    @property
    def state(self) -> int:
        return int(self.table.state)

    @state.setter
    def state(self, value: int) -> None:
        self.table.state = value

    def open(self, ino: int, flags: int = 0) -> int:
        node = self.node(ino)
        if node is None:
            raise DriverError("not_found", "no such entry")
        if flags & WRITE_FLAGS:
            raise DriverError("read_only", "this version is read-only")
        if node.kind != FILE:
            raise DriverError("not_found", "not a file")
        handle = int(self.table.open(ino))
        if not handle:
            raise DriverError("switched_off", "this mount is being unmounted")
        return handle

    def release(self, handle: int) -> None:
        self._scans.pop(handle, None)
        self.table.release(handle)

    def quiesce(self, handle: int) -> None:
        self.table.quiesce(handle)

    def opened_by(self, handle: int, pid: int) -> None:
        if pid > 0:
            self.table.set_pid(handle, pid)

    def note_reader(self, handle: int) -> None:
        scans = self._scans.get(handle)
        if scans is None:  # asked at the first read: an open alone costs no look at the process
            pid = self.table.pid(handle)
            if not pid:
                self._reader.scanner = False
                return
            scans = self._scans[handle] = programs.is_scanner(pid)
        self._reader.scanner = scans

    def open_programs(self) -> list[int]:
        return list(self.table.pids())

    def open_count(self) -> int:
        return int(self.table.open_count())
