"""A writable view over a pinned snapshot. The base is never changed: edits land in the overlay folder, every change to the
namespace is journaled before it is acknowledged (Lean models: `DriverOverlay`, `DriverJournal`), and a commit turns the
difference into one commit through the single commit writer.

Layout of an overlay folder: `files/<id>` upper files, `journal.log` (one JSON record per line), `meta.json`,
`points/<n>.json` restore points (Lean model: `DriverRestorePoint`). A restore point does not copy the files: it pins them,
so that the next writer gets its own copy."""
from __future__ import annotations

import json
import os
import shutil
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from av_driver.core import faults
from av_driver.errors import DriverError
from av_driver.fs import lazyfile, provenance
from av_driver.fs.host import WRITE_FLAGS, MountHost, Stat
from av_driver.fs.tree import DIR, FILE, ROOT
from av_driver.rules import mountstate, names, ovjournal
from av_driver.rules import overlay as rule
from av_driver.rules import restorepoint
from av_sdk.storage import FileEntry, Snapshot

CHUNK = 4 << 20
POINT_EVERY = 600.0
O_TRUNC = 0o1000
_SEEK = threading.Lock()
Ref = tuple[str, Any]  # ("b", base path) or ("u", upper file id)


def _join(parent: str, name: str) -> str:
    return f"{parent}/{name}" if parent else name


def _parent(path: str) -> tuple[str, str]:
    head, _, tail = path.rpartition("/")
    return head, tail


def folder_for(base: Path, point: str, source: str, new: str) -> Path:
    """Where an unnamed editable mount keeps its changes. Changes an earlier mount of `source` at the same place never
    committed or discarded (its runtime died) come back; otherwise the folder is `new`."""
    owner = {"point": os.path.normcase(os.path.abspath(point)), "source": source}
    for found in sorted(base.glob("*/owner.json")):
        try:
            if json.loads(found.read_bytes()) == owner and (found.parent / "journal.log").stat().st_size:
                return found.parent
        except (OSError, ValueError):
            continue
    (base / new).mkdir(parents=True, exist_ok=True)
    (base / new / "owner.json").write_bytes(json.dumps(owner).encode("utf-8"))
    return base / new


class Overlay(MountHost):
    writable = True
    provenance_folder = False  # a changed file is not the commit's: asked for with `av fs provenance`

    def __init__(self, snapshot: Snapshot, service: Any, root: Path, ranged: Any = None, *, temporary: bool = False,
                 adopt: bool = False) -> None:
        super().__init__(snapshot, service, ranged)
        self.root, self.temporary = Path(root), temporary
        self.keeps_changes = adopt  # a checkpoint folder unmounts with files still waiting; they are there next time
        self.last_change = 0.0  # the last rename, delete or create, for write-back's grouping
        self.gate: Callable[[int], None] | None = None  # asked before each write
        self.on_fsync: Callable[[str], None] | None = None
        self.files_dir = self.root / "files"
        self.files_dir.mkdir(parents=True, exist_ok=True)
        self._journal = self.root / "journal.log"
        meta = self.root / "meta.json"
        try:
            known = json.loads(meta.read_bytes().decode("utf-8")).get("commit")
        except (OSError, ValueError):
            known = None
        changed = self._journal.is_file() and self._journal.stat().st_size > 0
        if known and known != snapshot.commit and not adopt and changed:  # a checkpoint folder keeps its files across commits
            raise DriverError("validation", f"the folder holds unsaved changes made on version {known}: mount it with "
                                            f"--ref {known} to get them back, then commit or discard them")
        meta.write_bytes(json.dumps({"version": 1, "commit": snapshot.commit}).encode("utf-8"))
        self._oplock = threading.RLock()
        self._fds: dict[int, int] = {}
        self._handles: dict[int, dict[str, Any]] = {}
        self._reset_view(snapshot)
        self._lazy: dict[int, lazyfile.LazyFile] = {}  # upper files that still take blocks from the base
        self._frozen: set[int] = set()  # upper files being committed: a writer gets its own copy
        self.points_dir = self.root / "points"
        self.points_dir.mkdir(exist_ok=True)
        for unfinished in self.points_dir.glob("*.partial"):  # a point a stopped process never completed
            unfinished.unlink(missing_ok=True)
        self._pinned: set[int] = self._pinned_files()
        self.last_point = time.time()
        self._next_fid = 1 + max([int(p.name) for p in self.files_dir.iterdir() if p.name.isdigit()] + [0])
        self._ino: dict[str, int] = {"": ROOT}
        self._path: dict[int, str] = {ROOT: ""}
        self._recover()

    # -- the namespace -----------------------------------------------------------------------------------------

    _restored = 0.0  # when a restore point last replaced the whole view

    def _reset_view(self, snapshot: Snapshot) -> None:
        self.view: dict[str, Ref] = {p: ("b", p) for p in snapshot.files}
        self._uppers: set[str] = set()  # the paths whose content is in the folder, so that few changes cost little
        self.dirs: set[str] = {""}
        for path in snapshot.files:
            parts = path.split("/")
            self.dirs.update("/".join(parts[:i]) for i in range(1, len(parts)))
        self.modes: dict[str, int] = {}
        self._children: dict[str, set[str]] = {}
        # folder -> when its entries last changed. A client that keeps names (FUSE-T is NFS underneath) looks again only when
        # this moves, so a name that came back would stay "no such file" without it.
        self._changed: dict[str, float] = {}
        for path in list(self.view) + [d for d in self.dirs if d]:
            self._link(path)
        self._changed.clear()

    def _link(self, path: str) -> None:
        parent, name = _parent(path)
        names = self._children.setdefault(parent, set())
        if name not in names:  # writing into a file that is there moves no folder's time
            names.add(name)
            self._changed[parent] = time.time()

    def _unlink_name(self, path: str) -> None:
        parent, name = _parent(path)
        self._children.get(parent, set()).discard(name)
        self._changed[parent] = time.time()

    def _kind(self, path: str) -> str | None:
        if path in self.view:
            return FILE
        return DIR if path in self.dirs else None

    def dirty(self) -> bool:
        return bool(self.changes())

    # -- the journal -------------------------------------------------------------------------------------------

    def _recover(self) -> None:
        ops: list[dict[str, Any]] = []
        log: list[tuple[int, int]] = []
        try:
            lines = self._journal.read_bytes().decode("utf-8").split("\n")
        except OSError:
            lines = []
        except UnicodeDecodeError as exc:  # records are ASCII: this is not a cut-off write
            raise self._damaged() from exc
        for number, line in enumerate(lines):
            try:
                rec = json.loads(line)
            except (ValueError, RecursionError) as exc:
                if any(lines[number + 1:]):  # only the last record can be torn; more after it means damage
                    raise self._damaged() from exc
                break
            if isinstance(rec, dict) and rec.get("k") == ovjournal.END:
                log.append((ovjournal.END, 0))
            elif isinstance(rec, dict) and isinstance(rec.get("a"), dict):
                ops.append(rec["a"])
                log.append((ovjournal.STEP, len(ops) - 1))
            else:  # whole JSON of the wrong shape is damage, not a torn write: keep the journal and every file
                raise self._damaged()
        for index in ovjournal.recover(log):
            try:
                self._apply(ops[index])
            except (KeyError, TypeError, ValueError, AttributeError, IndexError) as exc:
                raise self._damaged() from exc
        keep = [json.dumps({"k": k, **({"a": ops[a]} if k == ovjournal.STEP else {})}) for k, a in ovjournal.canon(log)]
        self._journal.write_bytes(("\n".join(keep) + "\n" if keep else "").encode("utf-8"))
        known = {str(ref[1]) for ref in self.view.values() if ref[0] == "u"} | {str(fid) for fid in self._pinned}
        for stray in self.files_dir.iterdir():
            if stray.name.split(".")[0] not in known or stray.name.endswith(".partial"):
                stray.unlink()
        for name in known:
            if (self.files_dir / name).exists():
                found = lazyfile.LazyFile.load(self.files_dir / name)
                if found is not None:
                    self._lazy[int(name)] = found

    def _damaged(self) -> DriverError:
        return DriverError("integrity_failed", f"the change journal {self._journal} is damaged; its files are untouched")

    def _record(self, op: dict[str, Any]) -> None:
        """Journal one namespace operation (a step and its end), durable before it is applied and acknowledged."""
        line = json.dumps({"k": ovjournal.STEP, "a": op}) + "\n" + json.dumps({"k": ovjournal.END}) + "\n"
        faults.point("overlay.before-journal")
        with open(self._journal, "ab") as handle:
            handle.write(line.encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
        faults.point("overlay.after-journal")
        self._apply(op)
        self.last_change = time.time()

    def _there(self, path: str) -> bool:
        return path in self.view or path in self.dirs or any(p.startswith(path + "/") for p in self.view)

    def _apply(self, op: dict[str, Any]) -> None:
        kind = op["t"]
        # a base can lose a file between runs (a data source changed): replaying a step on it changes nothing
        if kind in ("delete", "rename") and not self._there(op["path"] if kind == "delete" else op["src"]):
            return
        if kind == "write":
            rule.apply_step(self.view, (rule.WRITE, op["path"], ("u", op["fid"])))
            self._uppers.add(op["path"])
            self._link(op["path"])
        elif kind == "delete":
            rule.apply_step(self.view, (rule.DELETE, op["path"], None))
            self._uppers.discard(op["path"])
            self.modes.pop(op["path"], None)
            self._unlink_name(op["path"])
        elif kind == "rename":
            self._rename_paths(op["src"], op["dst"])
        elif kind == "mkdir":
            self.dirs.add(op["path"])
            self._link(op["path"])
        elif kind == "rmdir":
            self.dirs.discard(op["path"])
            self._unlink_name(op["path"])
        elif kind == "chmod":
            self.modes[op["path"]] = op["mode"]
        elif kind == "state":
            self._load_state(op)

    def _state(self) -> dict[str, Any]:
        """The whole namespace as one self-contained record."""
        return {"t": "state", "view": {p: list(r) for p, r in self.view.items()}, "dirs": sorted(self.dirs), "modes": dict(self.modes)}

    def _load_state(self, state: dict[str, Any]) -> None:
        self.view = {p: (r[0], r[1]) for p, r in state["view"].items() if r[0] == "u" or r[1] in self.snapshot.files}
        self._uppers = {p for p, r in self.view.items() if r[0] == "u"}
        self.dirs = set(state["dirs"])
        self.modes = dict(state["modes"])
        self._children = {}
        for path in list(self.view) + [d for d in self.dirs if d]:
            self._link(path)

    def _rename_paths(self, src: str, dst: str) -> None:
        if src in self.view:
            if dst in self.view:
                self._unlink_name(dst)
            rule.apply_step(self.view, (rule.RENAME, src, dst))
            self._renamed(src, dst)
            if src in self.modes:
                self.modes[dst] = self.modes.pop(src)
            self._unlink_name(src)
            self._link(dst)
            self._move_ino(src, dst)
            return
        files, folders = self._under(src)
        for old in files:
            new = dst + old[len(src):]
            rule.apply_step(self.view, (rule.RENAME, old, new))
            self._renamed(old, new)
            if old in self.modes:
                self.modes[new] = self.modes.pop(old)
            self._link(new)
        dirs = {d: dst + d[len(src):] for d in folders}
        for old, new in dirs.items():
            self.dirs.discard(old)
            self.dirs.add(new)
            self._children[new] = self._children.pop(old, set())
        self._unlink_name(src)
        self._link(dst)
        self._move_ino(src, dst)

    def _under(self, folder: str) -> tuple[list[str], list[str]]:
        """(files below `folder`, folders from `folder` down), found through the folders' entries, not by reading every path."""
        files: list[str] = []
        folders, waiting = [], [folder] if folder in self.dirs else []
        while waiting:
            at = waiting.pop()
            folders.append(at)
            for name in self._children.get(at, ()):
                path = _join(at, name)
                if path in self.view:
                    files.append(path)
                elif path in self.dirs:
                    waiting.append(path)
        return files, folders

    def _renamed(self, old: str, new: str) -> None:
        if old in self._uppers:
            self._uppers.remove(old)
            self._uppers.add(new)
        else:
            self._uppers.discard(new)

    def _move_ino(self, src: str, dst: str) -> None:
        prefix = src + "/"
        folder = dst in self.dirs  # only a folder takes other names with it
        for old in [p for p in self._ino if p == src or p.startswith(prefix)] if folder else [src] if src in self._ino else []:
            ino = self._ino.pop(old)
            new = dst + old[len(src):]
            self._ino[new] = ino
            self._path[ino] = new

    # -- inodes ------------------------------------------------------------------------------------------------

    def _ino_for(self, path: str) -> int:
        with self._oplock:
            ino = self._ino.get(path)
            if ino is None:
                ino = len(self._path) + 1
                while ino in self._path:
                    ino += 1
                self._ino[path], self._path[ino] = ino, path
            return ino

    def _path_of(self, ino: int) -> str:
        path = self._path.get(ino)
        if path is None or (path and self._kind(path) is None):
            raise DriverError("not_found", "no such entry")
        return path

    # -- names and attributes ----------------------------------------------------------------------------------

    def lookup(self, parent: int, name: str) -> int:
        if not names.good_name(name):
            raise DriverError("not_found", f"{name!r} is not here")
        path = _join(self._path_of(parent), name)
        if self._kind(path) is None:
            raise DriverError("not_found", f"{name!r} is not here")
        return self._ino_for(path)

    def _size_and_time(self, path: str) -> tuple[int, float]:
        kind, ref = self.view[path]
        if kind == "b":
            return self.snapshot.files[ref].size, self.snapshot.timestamp
        info = (self.files_dir / str(ref)).stat()
        return info.st_size, info.st_mtime

    def getattr(self, ino: int) -> Stat:
        path = self._path_of(ino)
        if self._kind(path) == DIR:
            changed = max(self.snapshot.timestamp, self._restored, self._changed.get(path, 0.0))
            return Stat(ino, DIR, 0, 0o755, changed, 2)
        size, mtime = self._size_and_time(path)
        return Stat(ino, FILE, size, self.modes.get(path, 0o644), mtime, 1)

    def readdir(self, ino: int, offset: int = 0, count: int = 1 << 30) -> list[tuple[str, int, str]]:
        path = self._path_of(ino)
        if self._kind(path) != DIR:
            raise DriverError("not_found", "not a folder")
        listing = sorted(n for n in self._children.get(path, ()) if not self._parked(_join(path, n)))
        return [(n, self._ino_for(_join(path, n)), self._kind(_join(path, n)) or FILE) for n in listing[offset:offset + count]]

    def provenance_of(self, ino: int) -> dict[str, Any]:
        path = self._path_of(ino)
        if self._kind(path) != FILE:
            raise DriverError("not_found", "not a file")
        kind, ref = self.view[path]
        if kind != "b":
            return {"schema": provenance.SCHEMA, "file": path, "commit": self.snapshot.commit, "verified": False, "pieces": [],
                    "changed": True}
        entry = self.snapshot.files[ref]
        return provenance.document(self.snapshot.commit, entry, self.seen.get(entry.path, {}))

    # -- opening and reading -----------------------------------------------------------------------------------

    def _new_upper(self) -> int:
        with self._oplock:
            fid = self._next_fid
            self._next_fid += 1
            return fid

    def _copy_up(self, path: str) -> int:
        kind, ref = self.view[path]
        if kind == "u":
            if int(ref) not in self._frozen and int(ref) not in self._pinned:
                return int(ref)
            fid = self._new_upper()
            shutil.copyfile(self.upper(int(ref)), self.files_dir / str(fid))
            self._record({"t": "write", "path": path, "fid": fid})
            return fid
        entry: FileEntry = self.snapshot.files[ref]
        fid = self._new_upper()
        if entry.size >= lazyfile.LAZY_FROM:
            self._lazy[fid] = lazyfile.LazyFile.create(self.files_dir / str(fid), ref, entry.hash, entry.size, lazyfile.BLOCK)
            self._record({"t": "write", "path": path, "fid": fid})
            return fid
        target = self.files_dir / str(fid)
        with open(target, "wb") as out:
            offset = 0
            while offset < entry.size:
                data = self._read(entry, offset, CHUNK)
                out.write(data)
                offset += len(data)
            out.flush()
            os.fsync(out.fileno())
        self._record({"t": "write", "path": path, "fid": fid})
        return fid

    # -- files that are not copied in full yet ------------------------------------------------------------------

    def _base_of(self, found: lazyfile.LazyFile) -> Callable[[int, int], bytes]:
        entry = self.snapshot.files.get(found.path)
        if entry is None or entry.hash != found.digest:
            raise DriverError("integrity_failed", f"the version {found.path} was copied from is not mounted")
        return lambda offset, length: self._read(entry, offset, length)

    def _on_lazy(self, fid: int, call: Callable[[lazyfile.LazyFile], Any]) -> tuple[bool, Any]:
        """Runs `call` under the file's lock while it is still partial; (False, None) once it is an ordinary file."""
        found = self._lazy.get(fid)
        if found is not None:
            with found.lock:
                if self._lazy.get(fid) is found:
                    return True, call(found)
        return False, None

    def upper(self, fid: int) -> Path:
        """The upper file `fid` with all of its content: what anything that reads it as a whole must use."""

        def fill(found: lazyfile.LazyFile) -> None:
            found.complete(self._base_of(found))
            del self._lazy[fid]

        self._on_lazy(fid, fill)
        return self.files_dir / str(fid)

    def _keep_base(self, snapshot: Snapshot) -> None:
        """Before the mounted version changes: whatever could not be read from `snapshot` is copied now."""
        for fid, found in list(self._lazy.items()):
            entry = snapshot.files.get(found.path)
            if entry is None or entry.hash != found.digest:
                self.upper(fid)

    def open(self, ino: int, flags: int = 0) -> int:
        with self._oplock:
            path = self._path_of(ino)
            if self._kind(path) != FILE:
                raise DriverError("not_found", "not a file")
            if not mountstate.may_start_read(self.state):
                raise DriverError("switched_off", "this mount is being unmounted")
            writing = bool(flags & WRITE_FLAGS & ~0o100 & ~O_TRUNC) or bool(flags & O_TRUNC)
            fd = None
            if writing:
                fid = self._copy_up(path)
                fd = os.open(self.files_dir / str(fid), os.O_RDWR | getattr(os, "O_BINARY", 0))
                if flags & O_TRUNC:
                    self._cut(fid, fd, 0)
            self._next += 1
            self._open[self._next] = ino
            ref = self.view[path]
            # The entry as it was opened: the base may move under an open file (write-back, checkpoints).
            self._handles[self._next] = {"fd": fd, "ref": ref, "path": path,
                                         "entry": self.snapshot.files[ref[1]] if ref[0] == "b" else None}
            return self._next

    def create(self, parent: int, name: str, mode: int = 0o644) -> int:
        with self._oplock:
            ppath = self._path_of(parent)
            if self._kind(ppath) != DIR:
                raise DriverError("not_found", "not a folder")
            if not names.good_name(name):
                raise DriverError("validation", f"{name!r} cannot be used as a name")
            path = _join(ppath, name)
            if self._kind(path) is not None:
                raise DriverError("validation", f"{name!r} exists")
            fid = self._new_upper()
            (self.files_dir / str(fid)).write_bytes(b"")
            self._record({"t": "write", "path": path, "fid": fid})
            if mode & 0o111:
                self._record({"t": "chmod", "path": path, "mode": 0o755})
            return self.open(self._ino_for(path), 0o2)

    def read(self, handle: int, offset: int, length: int) -> bytes:
        with self._oplock:
            info = self._handles.get(handle)
            if info is None or not mountstate.may_start_read(self.state):
                raise DriverError("switched_off" if info is not None else "not_found", "this handle is closed or the mount is going away")
            self._running += 1
        self.note_reader(handle)
        try:
            offset, length = max(0, offset), max(0, length)
            kind, ref = info["ref"]
            if kind == "b":
                return self._read(info["entry"], offset, length)
            fd = info["fd"]
            if fd is None:
                fd = os.open(self.files_dir / str(ref), os.O_RDONLY | getattr(os, "O_BINARY", 0))
                try:
                    return self._read_upper(int(ref), fd, length, offset)
                finally:
                    os.close(fd)
            return self._read_upper(int(ref), fd, length, offset)
        finally:
            with self._oplock:
                self._running -= 1
                idle = self._running == 0
            if idle and self._on_idle is not None:
                self._on_idle()

    def release(self, handle: int) -> None:
        with self._oplock:
            info = self._handles.pop(handle, None)
            self._open.pop(handle, None)
            self.openers.pop(handle, None)
            self._quiet.discard(handle)
        if info and info["fd"] is not None:
            try:
                self._sync(int(info["ref"][1]), info["fd"])  # what a program closed is on the disk
            finally:
                os.close(info["fd"])

    # -- writing -----------------------------------------------------------------------------------------------

    def write(self, handle: int, offset: int, data: bytes) -> int:
        info = self._handles.get(handle)
        if info is None or info["fd"] is None:
            raise DriverError("read_only", "this handle was opened for reading")
        if offset < 0:
            raise DriverError("validation", "negative offset")
        if self.gate is not None:
            self.gate(len(data))
        partial, done = self._on_lazy(int(info["ref"][1]), lambda f: f.write(info["fd"], offset, data, self._base_of(f)))
        return int(done) if partial else _pwrite(info["fd"], data, offset)

    def _read_upper(self, fid: int, fd: int, length: int, offset: int) -> bytes:
        partial, data = self._on_lazy(fid, lambda f: f.read(fd, offset, length, self._base_of(f)))
        return bytes(data) if partial else _pread(fd, length, offset)

    def _sync(self, fid: int, fd: int) -> None:
        if not self._on_lazy(fid, lambda f: f.sync(fd))[0]:
            os.fsync(fd)

    def _cut(self, fid: int, fd: int, size: int) -> None:
        if not self._on_lazy(fid, lambda f: f.truncate(fd, size))[0]:
            os.ftruncate(fd, size)

    def truncate(self, ino: int, size: int) -> None:
        with self._oplock:
            path = self._path_of(ino)
            if self._kind(path) != FILE:
                raise DriverError("not_found", "not a file")
            fid = self._copy_up(path)
            fd = os.open(self.files_dir / str(fid), os.O_RDWR | getattr(os, "O_BINARY", 0))
            try:
                self._cut(fid, fd, max(0, size))
            finally:
                os.close(fd)

    def fsync(self, handle: int) -> None:
        info = self._handles.get(handle)
        if info and info["fd"] is not None:
            self._sync(int(info["ref"][1]), info["fd"])
            if self.on_fsync is not None:
                self.on_fsync(info["path"])

    def unlink(self, parent: int, name: str) -> None:
        with self._oplock:
            path = _join(self._path_of(parent), name)
            if self._kind(path) != FILE:
                raise DriverError("not_found", f"{name!r} is not a file here")
            self._record({"t": "delete", "path": path})
            self._drop_orphans()

    def mkdir(self, parent: int, name: str) -> int:
        with self._oplock:
            ppath = self._path_of(parent)
            path = _join(ppath, name)
            if self._kind(ppath) != DIR or not names.good_name(name) or name == ".av":
                raise DriverError("validation", f"{name!r} cannot be created here")
            if self._kind(path) is not None:
                raise DriverError("validation", f"{name!r} exists")
            self._record({"t": "mkdir", "path": path})
            return self._ino_for(path)

    def rmdir(self, parent: int, name: str) -> None:
        with self._oplock:
            path = _join(self._path_of(parent), name)
            if self._kind(path) != DIR:
                raise DriverError("not_found", f"{name!r} is not a folder here")
            if self._children.get(path):
                raise DriverError("validation", f"{name!r} is not empty")
            self._record({"t": "rmdir", "path": path})

    def rename(self, parent: int, name: str, new_parent: int, new_name: str) -> None:
        with self._oplock:
            src, dst = _join(self._path_of(parent), name), _join(self._path_of(new_parent), new_name)
            if self._kind(src) is None:
                raise DriverError("not_found", f"{name!r} is not here")
            if not names.good_name(new_name) or dst == src or dst.startswith(src + "/"):
                raise DriverError("validation", "that name cannot be used")
            if self._kind(self._path_of(new_parent)) != DIR:
                raise DriverError("not_found", "the target folder is not here")
            target = self._kind(dst)
            if target == DIR and (self._kind(src) != DIR or self._children.get(dst)):
                raise DriverError("validation", f"{new_name!r} exists and is not an empty folder")
            if target == FILE and self._kind(src) == DIR:
                raise DriverError("validation", f"{new_name!r} is a file")
            if target == DIR:
                self._record({"t": "rmdir", "path": dst})
            self._record({"t": "rename", "src": src, "dst": dst})
            self._drop_orphans()

    def chmod(self, ino: int, mode: int) -> None:
        with self._oplock:
            path = self._path_of(ino)
            if self._kind(path) == FILE:
                self._record({"t": "chmod", "path": path, "mode": 0o755 if mode & 0o111 else 0o644})

    def _drop_orphans(self) -> None:
        """Upper files that no name and no open handle refers to any more."""
        live = {str(self.view[p][1]) for p in self._uppers} | {str(h["ref"][1]) for h in self._handles.values() if h["ref"][0] == "u"}
        live |= {str(fid) for fid in self._pinned}
        for fid in [f for f in self._lazy if str(f) not in live]:
            del self._lazy[fid]  # a partly copied file that is gone must not be completed later
        for stray in self.files_dir.iterdir():
            if stray.name.split(".")[0] not in live:
                try:
                    stray.unlink()
                except OSError:
                    pass

    # -- difference, commit, discard ---------------------------------------------------------------------------

    def _content(self, ref: Ref) -> Any:
        return self.snapshot.files[ref[1]].hash if ref[0] == "b" else ("u", ref[1])

    def _parked(self, path: str) -> bool:
        """A file that FUSE renamed aside because a program still held it when it was removed (macOS, `.fuse_hidden*`):
        not shown and never committed."""
        return path.rsplit("/", 1)[-1].startswith(".fuse_hidden") and path not in self.snapshot.files

    def changes(self) -> dict[str, Any]:
        """path -> new content marker, or None for a deletion, against the base."""
        base = {p: e.hash for p, e in self.snapshot.files.items()}
        view = {p: self._content(r) for p, r in self.view.items() if not self._parked(p)}
        return rule.diff(base, view)

    def diff(self) -> dict[str, list[str]]:
        changed = self.changes()
        added = sorted(p for p, c in changed.items() if c is not None and p not in self.snapshot.files)
        modified = sorted(p for p, c in changed.items() if c is not None and p in self.snapshot.files)
        removed = sorted(p for p, c in changed.items() if c is None)
        return {"added": added, "modified": modified, "removed": removed}

    def commit_sources(self) -> dict[str, Any]:
        """What `storage.commit_changes` needs: the upper file for new content, the base tree entry for a renamed base file."""
        out: dict[str, Any] = {}
        for path, content in self.changes().items():
            if content is None:
                out[path] = None
                continue
            kind, ref = self.view[path]
            out[path] = self.upper(int(ref)) if kind == "u" else {"__base_entry__": ref}
        return out

    def discard(self, keep_open: bool = False) -> None:
        """Back to the base. `keep_open`: after a commit that was allowed with files open, the copies programs still hold stay
        in the folder, so what they write next is not lost."""
        with self._oplock:
            for quiet in list(self._quiet):
                self.release(quiet)
            if self._handles and not keep_open:
                raise DriverError("validation", "files are open: close them first")
            held = {info["path"]: int(info["ref"][1]) for info in self._handles.values()
                    if info["ref"][0] == "u" and self.view.get(info["path"]) == ("u", info["ref"][1])}
            modes = {path: self.modes[path] for path in held if path in self.modes}
            self.save_point("before discard")
            self._journal.write_bytes(b"")
            for stray in self.files_dir.iterdir():
                if int(stray.name.split(".")[0]) not in self._pinned | set(held.values()):
                    stray.unlink()
            self._lazy = {fid: found for fid, found in self._lazy.items() if fid in self._pinned | set(held.values())}
            self._reset_view(self.snapshot)
            self._ino = {"": ROOT}
            self._path = {ROOT: ""}
            if held:
                state = self._state()
                for path, fid in held.items():
                    state["view"][path] = ["u", fid]
                    parts = path.split("/")
                    state["dirs"] = sorted({*state["dirs"], *("/".join(parts[:i]) for i in range(1, len(parts)))})
                state["modes"].update(modes)
                self._record(state)

    def rebase(self, snapshot: Snapshot) -> None:
        """After a commit: the new commit is the base, and the overlay starts clean on top of it."""
        from av_driver.fs.tree import Tree

        with self._oplock:
            self._keep_base(snapshot)
            self.snapshot, self.tree = snapshot, Tree.from_snapshot(snapshot)
            self.discard(keep_open=True)
            (self.root / "meta.json").write_bytes(json.dumps({"version": 1, "commit": snapshot.commit}).encode("utf-8"))

    def unmount(self, *, dirty: bool = False, discard: bool = False, deadline_passed: bool = False) -> int:
        state = super().unmount(dirty=self.dirty() and not self.keeps_changes, discard=discard, deadline_passed=deadline_passed)
        if discard or self.temporary:
            if self.state == mountstate.UNMOUNTED or discard:
                shutil.rmtree(self.root, ignore_errors=True)
        return state

    # -- committing part of the folder (checkpoint folders) ----------------------------------------------------

    def materialize(self, path: str) -> None:
        """A renamed or unchanged base file gets its own copy, so its content can be sent somewhere else."""
        with self._oplock:
            self._copy_up(path)

    def upper_states(self) -> dict[str, tuple[int, float, str]]:
        """path -> (open handles, seconds since the last write, version) of every file written here."""
        with self._oplock:
            opened: dict[str, int] = {}
            for handle, info in self._handles.items():
                if info["ref"][0] == "u" and info["fd"] is not None and handle not in self._quiet:
                    opened[str(info["ref"][1])] = opened.get(str(info["ref"][1]), 0) + 1
            out = {}
            for path, (kind, ref) in self.view.items():
                if kind == "u":
                    found = (self.files_dir / str(ref)).stat()
                    out[path] = (opened.get(str(ref), 0), time.time() - found.st_mtime, f"{ref}:{found.st_mtime_ns}:{found.st_size}")
            return out

    def freeze(self, paths: list[str]) -> dict[str, Path]:
        """The upper files of `paths`, which no writer changes from now on."""
        with self._oplock:
            found = {p: int(self.view[p][1]) for p in paths if self.view.get(p, ("b", ""))[0] == "u"}
            self._frozen.update(found.values())
            return {p: self.upper(fid) for p, fid in found.items()}

    def thaw(self) -> None:
        with self._oplock:
            self._frozen.clear()

    def adopt_commit(self, snapshot: Snapshot, committed: dict[str, str]) -> None:
        """`committed` (path -> version) is now part of `snapshot`, the new base. Every other change stays as it was."""
        from av_driver.fs.tree import Tree

        with self._oplock:
            states = self.upper_states()
            # A file still open for writing stays in the overlay: its handle keeps writing there.
            writing = {str(h["ref"][1]) for h in self._handles.values() if h["ref"][0] == "u" and h["fd"] is not None}
            keep = {p: ref for p, ref in self.view.items()
                    if (ref[0] == "u" and (p not in committed or states[p][2] != committed[p] or str(ref[1]) in writing))
                    or (ref[0] == "b" and ref[1] != p and p not in committed)}
            removed = [p for p in self.snapshot.files if p not in self.view and p not in committed]
            empty = [d for d in self.dirs if d and not any(p.startswith(d + "/") for p in self.view)]
            modes = dict(self.modes)
            self._keep_base(snapshot)
            self.snapshot, self.tree = snapshot, Tree.from_snapshot(snapshot)
            self._reset_view(snapshot)
            for path in removed:
                self.view.pop(path, None)
            self.view.update(keep)
            self.dirs.update(empty)
            for path in keep:
                parts = path.split("/")
                self.dirs.update("/".join(parts[:i]) for i in range(1, len(parts)))
            self.modes = {p: m for p, m in modes.items() if p in keep}
            (self.root / "meta.json").write_bytes(json.dumps({"version": 1, "commit": snapshot.commit}).encode("utf-8"))
            self._rewrite_journal()
            self._frozen.clear()
            self._drop_orphans()

    def _rewrite_journal(self) -> None:
        """Replaces the journal with the present state in one atomic step."""
        state = self._state()
        line = json.dumps({"k": ovjournal.STEP, "a": state}) + "\n" + json.dumps({"k": ovjournal.END}) + "\n"
        partial = self._journal.with_suffix(".new")
        with open(partial, "wb") as handle:
            handle.write(line.encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
        faults.point("overlay.before-rewrite")
        os.replace(partial, self._journal)
        self._load_state(state)

    # -- restore points ----------------------------------------------------------------------------------------

    def _read_points(self) -> list[dict[str, Any]]:
        """Newest first."""
        found = []
        for path in self.points_dir.glob("*.json"):
            try:
                found.append(json.loads(path.read_bytes().decode("utf-8")))
            except (OSError, ValueError):
                continue  # a torn write: that point never existed
        return sorted(found, key=lambda p: p["id"], reverse=True)

    def _pinned_files(self) -> set[int]:
        return {int(ref[1]) for point in self._read_points() for ref in point["state"]["view"].values() if ref[0] == "u"}

    def save_point(self, reason: str) -> dict[str, Any] | None:
        """Remembers the folder as it is now. None when nothing differs from the newest point, or from the version itself."""
        with self._oplock:
            points = self._read_points()
            writing = {str(h["ref"][1]) for h in self._handles.values() if h["ref"][0] == "u" and h["fd"] is not None}
            state = self._state()
            self.last_point = time.time()
            marks = {p: self._mark(r) for p, r in self.view.items() if r[0] == "u"}
            if not points and not self.changes():
                return None
            if points and points[0]["commit"] == self.snapshot.commit and points[0]["marks"] == marks and \
                    points[0]["state"]["dirs"] == state["dirs"] and points[0]["state"]["modes"] == state["modes"] and \
                    {p: r for p, r in points[0]["state"]["view"].items() if r[0] == "b"} == \
                    {p: r for p, r in state["view"].items() if r[0] == "b"} and set(points[0]["state"]["view"]) == set(state["view"]):
                return None
            for path, ref in list(state["view"].items()):
                if ref[0] == "u" and str(ref[1]) in writing:  # a writer still holds it: the point needs its own copy
                    fid = self._new_upper()
                    shutil.copyfile(self.upper(int(ref[1])), self.files_dir / str(fid))
                    state["view"][path] = ["u", fid]
            faults.point("point.after-files")
            uppers = [r[1] for r in state["view"].values() if r[0] == "u"]
            size = sum((self.files_dir / str(fid)).stat().st_size for fid in uppers)
            point = {"version": 1, "id": (points[0]["id"] + 1) if points else 1, "time": self.last_point, "reason": reason,
                     "commit": self.snapshot.commit, "bytes": size, "state": state, "marks": marks}
            partial = self.points_dir / f"{point['id']}.partial"
            partial.write_bytes(json.dumps(point).encode("utf-8"))
            faults.point("point.before-record")
            os.replace(partial, self.points_dir / f"{point['id']}.json")
            self._pinned.update(int(fid) for fid in uppers)
            self.prune_points()
            return point

    def _mark(self, ref: Ref) -> str:
        found = (self.files_dir / str(ref[1])).stat()
        return f"{found.st_mtime_ns}:{found.st_size}"

    def points(self) -> list[dict[str, Any]]:
        return [{k: p[k] for k in ("id", "time", "reason", "commit", "bytes")} for p in self._read_points()]

    def point_commit(self, number: int) -> str:
        return str(self._point(number)["commit"])

    def _point(self, number: int) -> dict[str, Any]:
        for point in self._read_points():
            if point["id"] == number:
                return point
        raise DriverError("not_found", f"there is no restore point {number}")

    def prune_points(self, now: float | None = None) -> int:
        with self._oplock:
            points = self._read_points()
            now = time.time() if now is None else now
            keep = set(restorepoint.kept([max(0, int(now - p["time"])) for p in points], [p["bytes"] for p in points]))
            for index, point in enumerate(points):
                if index not in keep:
                    (self.points_dir / f"{point['id']}.json").unlink(missing_ok=True)
            self._pinned = self._pinned_files()
            self._drop_orphans()
            return len(points) - len(keep)

    def restore_point(self, number: int, snapshot: Snapshot) -> None:
        """The folder as it was at point `number` (`snapshot` is that point's version). The present state is saved first."""
        from av_driver.fs.tree import Tree

        with self._oplock:
            point = self._point(number)
            for quiet in list(self._quiet):
                self.release(quiet)
            if self._handles:
                raise DriverError("validation", "files are open: close them first")
            if snapshot.commit != point["commit"]:
                raise DriverError("validation", "that restore point belongs to another version")
            self.save_point("before restore")
            self._keep_base(snapshot)
            self.snapshot, self.tree = snapshot, Tree.from_snapshot(snapshot)
            self._load_state(point["state"])
            self._restored = time.time()  # any folder may hold other names now
            faults.point("point.mid-restore")
            (self.root / "meta.json").write_bytes(json.dumps({"version": 1, "commit": snapshot.commit}).encode("utf-8"))
            self._rewrite_journal()
            self._ino = {"": ROOT}
            self._path = {ROOT: ""}
            self._drop_orphans()

    def settle(self, seconds: float) -> list[str]:
        """Upper files not modified for `seconds` and not open: finished writing."""
        now, open_fids = time.time(), {str(h["ref"][1]) for h in self._handles.values() if h["ref"][0] == "u"}
        done = []
        for path, (kind, ref) in self.view.items():
            if kind == "u" and str(ref) not in open_fids and now - (self.files_dir / str(ref)).stat().st_mtime >= seconds:
                done.append(path)
        return sorted(done)


def _pread(fd: int, length: int, offset: int) -> bytes:
    if hasattr(os, "pread"):
        return bytes(os.pread(fd, length, offset))
    with _SEEK:  # pragma: no cover - Windows has no pread
        os.lseek(fd, offset, os.SEEK_SET)
        return os.read(fd, length)


def _pwrite(fd: int, data: bytes, offset: int) -> int:
    if hasattr(os, "pwrite"):
        return int(os.pwrite(fd, data, offset))
    with _SEEK:  # pragma: no cover - Windows has no pwrite
        os.lseek(fd, offset, os.SEEK_SET)
        return os.write(fd, data)
