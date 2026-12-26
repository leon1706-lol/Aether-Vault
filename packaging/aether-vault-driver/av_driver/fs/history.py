"""Every branch, tag and commit of a repository in one read-only mount:

    branches/<name>/   tags/<name>/   commits/<hash>/

The list is fixed when the mount is made; a version is read only when something opens its folder."""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from av_driver.cache.ranged import RangedReader
from av_driver.cache.service import ObjectService
from av_driver.errors import DriverError
from av_driver.fs.host import MountHost, Stat
from av_driver.fs.tree import DIR, ROOT, Node, Tree
from av_driver.rules import history, mountstate
from av_sdk import storage
from av_sdk.storage import Snapshot

BRANCHES, TAGS, COMMITS = 2, 3, 4
TOPS = {"branches": BRANCHES, "tags": TAGS, "commits": COMMITS}
SHIFT = 32  # the inode of an entry is (version number << SHIFT) | its number inside the version
LISTED = 1000


@dataclass
class Version:
    name: str
    parent: int
    commit: str
    tree: Tree | None = None


class HistoryHost(MountHost):
    provenance_folder = False
    lazy = True

    def __init__(self, repository: Any, service: ObjectService, ranged: RangedReader | None = None, *, fold_case: bool = False,
                 prepare: Callable[[Snapshot], Snapshot] = lambda snapshot: snapshot) -> None:
        self.repository, self.service, self.ranged, self.prepare = repository, service, ranged, prepare
        self.started = time.time()
        self.state = mountstate.ACTIVE
        self.receipt = self.trace = None
        self.times, self.seen, self.readahead, self.served = {}, {}, None, 0
        self._lock, self._loading, self._adding = threading.Lock(), threading.Lock(), threading.Lock()
        self._next, self._open, self._quiet, self._running, self._on_idle = 0, {}, set(), 0, None
        self.openers: dict[int, int] = {}
        self._scanners: set[int] = set()
        self._reader = threading.local()
        self._versions: list[Version] = []  # position n is version number n + 1
        self._children: dict[int, dict[str, int]] = {BRANCHES: {}, TAGS: {}, COMMITS: {}}
        self.tree = Tree({ROOT: Node(ROOT, ROOT, "", DIR)}, self.started, "")
        self.snapshot = Snapshot(commit="", requested="all versions", timestamp=self.started)
        for parent, refs in ((BRANCHES, repository.branches()), (TAGS, repository.tags())):
            names = sorted(refs)
            for name, folder in zip(names, history.folders(names, fold_case)):
                self._add(parent, folder, refs[name])
        for commit in repository.recent_commits(LISTED):
            self._add(COMMITS, commit, commit)

    def _add(self, parent: int, folder: str, commit: str) -> int:
        self._versions.append(Version(folder, parent, commit))
        ino = len(self._versions) << SHIFT | ROOT
        self._children[parent][folder] = ino
        return ino

    def _version(self, ino: int) -> Version | None:
        number = ino >> SHIFT
        return self._versions[number - 1] if 0 < number <= len(self._versions) else None

    def _tree(self, version: Version) -> Tree:
        with self._loading:
            if version.tree is None:
                try:
                    version.tree = Tree.from_snapshot(self.prepare(self.repository.resolve(version.commit)))
                except storage.StorageError as error:
                    raise DriverError(error.reason if error.reason == "integrity_failed" else "not_found", str(error)) from error
            return version.tree

    def node(self, ino: int) -> Node | None:
        version = self._version(ino)
        if version is None:
            if ino == ROOT:
                return Node(ROOT, ROOT, "", DIR)
            name = next((n for n, i in TOPS.items() if i == ino), None)
            return None if name is None else Node(ino, ROOT, name, DIR)
        inner = ino & ((1 << SHIFT) - 1)
        if inner == ROOT:
            return Node(ino, version.parent, version.name, DIR)
        found = self._tree(version).node(inner)
        if found is None:
            return None
        return Node(ino, found.parent | (ino - inner), found.name, found.kind, found.size, found.entry)

    def _commit_of(self, ino: int) -> str:
        version = self._version(ino)
        return version.commit if version is not None else ""

    def lookup(self, parent: int, name: str) -> int:
        version = self._version(parent)
        if version is not None:
            found = self._tree(version).lookup(parent & ((1 << SHIFT) - 1), name)
            if found is not None:
                return found | (parent >> SHIFT << SHIFT)
        elif parent == ROOT:
            if name in TOPS:
                return TOPS[name]
        elif parent in self._children:
            known = self._children[parent].get(name)
            if known is not None:
                return known
            if parent == COMMITS and len(name) == 64 and all(c in "0123456789abcdef" for c in name):
                opened = Version(name, COMMITS, name)
                self._tree(opened)  # a hash that names nothing is not a folder, and leaves nothing behind
                with self._adding:
                    ino = self._children[COMMITS].get(name)
                    if ino is None:
                        ino = self._add(COMMITS, name, name)
                        self._versions[-1] = opened
                return ino
        raise DriverError("not_found", f"{name!r} is not here")

    def getattr(self, ino: int) -> Stat:
        node = self.node(ino)
        if node is None:
            raise DriverError("not_found", "no such entry")
        version = self._version(ino)
        stamp = self.started if version is None or version.tree is None else version.tree.timestamp
        if node.kind == DIR:
            return Stat(ino, DIR, 0, 0o555, stamp, 2)
        return Stat(ino, node.kind, node.size, 0o444, stamp, 1)

    def readdir(self, ino: int, offset: int = 0, count: int = 1 << 30) -> list[tuple[str, int, str]]:
        version = self._version(ino)
        if version is not None:
            entries = self._tree(version).readdir(ino & ((1 << SHIFT) - 1), offset, count)
            if not entries and self.getattr(ino).kind != DIR:
                raise DriverError("not_found", "not a folder of this version")
            high = ino >> SHIFT << SHIFT
            return [(name, child | high, kind) for name, child, kind in entries]
        if ino == ROOT:
            listing = list(TOPS.items())
        elif ino in self._children:
            listing = sorted(self._children[ino].items())
        else:
            raise DriverError("not_found", "not a folder")
        return [(name, child, DIR) for name, child in listing[offset:offset + count]]

    def total_size(self) -> int:
        return 0

    def entry_count(self) -> int:
        return 4 + len(self._versions)
