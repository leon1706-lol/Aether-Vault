"""The immutable node table of a mounted snapshot. Listing and `stat` never touch content."""
from __future__ import annotations

import contextlib
import gc
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

from av_driver.rules import names
from av_sdk.storage import FileEntry, Snapshot

ROOT = 1
DIR, FILE = "dir", "file"


_paused, _were_on, _pausing = 0, False, threading.Lock()


@contextlib.contextmanager
def without_collecting() -> Iterator[None]:
    """Reading and building a large tree makes hundreds of thousands of objects, and Python would look for garbage among them
    again and again while none is garbage yet. Mounts that run at the same time share one pause."""
    global _paused, _were_on
    with _pausing:
        if not _paused:
            _were_on = gc.isenabled()
            gc.disable()
        _paused += 1
    try:
        yield
    finally:
        with _pausing:
            _paused -= 1
            if not _paused and _were_on:
                gc.enable()


@dataclass(frozen=True)
class Node:
    ino: int
    parent: int
    name: str
    kind: str
    size: int = 0
    entry: FileEntry | None = None
    children: tuple[int, ...] = field(default=())


class Tree:
    def __init__(self, nodes: dict[int, Node], timestamp: float, commit: str) -> None:
        self._nodes, self.timestamp, self.commit = nodes, timestamp, commit
        self._by_name = {(n.parent, n.name): n.ino for n in nodes.values() if n.ino != ROOT}

    @classmethod
    def from_snapshot(cls, snapshot: Snapshot) -> Tree:
        """Builds the table. A path the mount would not accept (`..`, empty parts) fails the mount; nothing is dropped silently."""
        dirs: dict[tuple[str, ...], list[str]] = {(): []}
        files: dict[tuple[str, ...], FileEntry] = {}
        for path, entry in sorted(snapshot.files.items()):
            parts = tuple(path.split("/"))
            if not names.good_path(parts):
                raise ValueError(f"the snapshot holds a path the mount cannot show: {path!r}")
            files[parts] = entry
            for depth in range(1, len(parts)):
                dirs.setdefault(parts[:depth], [])
        ino_of: dict[tuple[str, ...], int] = {(): ROOT}
        for parts in sorted(list(dirs) + list(files), key=lambda p: (len(p), p)):
            if parts:
                ino_of[parts] = len(ino_of) + 1
        kids: dict[int, list[tuple[str, int]]] = {}
        for parts, ino in ino_of.items():
            if parts:
                kids.setdefault(ino_of[parts[:-1]], []).append((parts[-1], ino))
        nodes: dict[int, Node] = {}
        for parts, ino in ino_of.items():
            found = files.get(parts)
            parent = ino_of[parts[:-1]] if parts else ROOT
            children = tuple(i for _n, i in sorted(kids.get(ino, ())))
            nodes[ino] = Node(ino, parent, parts[-1] if parts else "", FILE if found else DIR,
                              found.size if found else 0, found, children)
        return cls(nodes, snapshot.timestamp, snapshot.commit)

    def node(self, ino: int) -> Node | None:
        return self._nodes.get(ino)

    def lookup(self, parent: int, name: str) -> int | None:
        if not names.good_name(name):
            return None
        return self._by_name.get((parent, name))

    def readdir(self, ino: int, offset: int = 0, count: int = 1 << 30) -> list[tuple[str, int, str]]:
        """Entries after the first `offset` ones, at most `count`, as (name, inode, kind); paged so a million entries never
        have to be listed at once. `.` and `..` are the caller's to add."""
        node = self._nodes.get(ino)
        if node is None or node.kind != DIR:
            return []
        return [(self._nodes[c].name, c, self._nodes[c].kind) for c in node.children[offset:offset + count]]

    def __len__(self) -> int:
        return len(self._nodes)

    def total_size(self) -> int:
        return sum(node.size for node in self._nodes.values())

    def case_collisions(self, fold: Callable[[str], str] = str.casefold) -> list[tuple[str, str]]:
        """Pairs of sibling names that are the same after `fold`: they cannot both be shown on a case-insensitive system."""
        found: list[tuple[str, str]] = []
        for node in self._nodes.values():
            seen: dict[str, str] = {}
            for child in node.children:
                name = self._nodes[child].name
                if (key := fold(name)) in seen:
                    found.append((seen[key], name))
                seen[key] = name
        return found

