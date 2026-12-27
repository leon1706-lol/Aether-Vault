"""The pinned listing of a source, on disk, so a folder of a million files does not have to live in memory."""
from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from av_driver.errors import DriverError
from av_driver.fs import naming
from av_driver.fs.tree import DIR, FILE, ROOT, Node
from av_driver.rules import names
from av_sdk.storage import FileEntry


def entry_of(path: str, size: int, version: str) -> FileEntry:
    """A source file as the mount sees it: no commit, no pieces; its "hash" is the version it is pinned to."""
    return FileEntry(path, size, f"{version}\n{path}", "source", "source", ())


def version_of(entry: FileEntry) -> str:
    return entry.hash.partition("\n")[0]


class ListingTree:
    """The same questions as `fs.tree.Tree`, answered from SQLite."""

    def __init__(self, path: Path, timestamp: float) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path, self.timestamp, self.commit = path, timestamp, ""
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.execute("CREATE TABLE IF NOT EXISTS nodes (ino INTEGER PRIMARY KEY, parent INTEGER, name TEXT, kind TEXT, "
                         "size INTEGER, version TEXT, path TEXT)")
        self._db.execute("CREATE UNIQUE INDEX IF NOT EXISTS by_name ON nodes (parent, name)")

    def fill(self, entries: Iterable[Any], *, fold_case: bool) -> None:
        """Replaces the listing. A name this computer cannot show fails the mount; nothing is left out silently."""
        folders: dict[str, int] = {"": ROOT}
        with self._lock, self._db:
            self._db.execute("DELETE FROM nodes")
            self._db.execute("INSERT INTO nodes VALUES (?,0,'',?,0,'','')", (ROOT, DIR))
            next_ino = ROOT
            for item in entries:
                parts = item.path.split("/")
                # `fold_case` is the Windows kind of mount, which also refuses characters such as `\` and `:`
                if not names.good_path(tuple(parts)) or (fold_case and not all(naming.showable(p, "windows") for p in parts)):
                    raise DriverError("validation", f"the source holds a name the mount cannot show: {item.path!r}")
                parent = ROOT
                for depth in range(1, len(parts) + 1):
                    path = "/".join(parts[:depth])
                    is_file = depth == len(parts)
                    if not is_file and path in folders:
                        parent = folders[path]
                        continue
                    next_ino += 1
                    try:
                        self._db.execute("INSERT INTO nodes VALUES (?,?,?,?,?,?,?)",
                                         (next_ino, parent, parts[depth - 1], FILE if is_file else DIR,
                                          item.size if is_file else 0, item.version if is_file else "", path))
                    except sqlite3.IntegrityError:
                        raise DriverError("validation", f"the source holds '{path}' both as a file and as a folder") from None
                    if not is_file:
                        folders[path] = parent = next_ino
            if fold_case:
                clash = self._db.execute("SELECT group_concat(path, ', ') FROM nodes GROUP BY parent, lower(name) "
                                         "HAVING COUNT(*) > 1 LIMIT 5").fetchall()
                if clash:
                    raise DriverError("validation", "names that differ only in case cannot be shown here: "
                                      + "; ".join(row[0] for row in clash))

    def save_as(self, path: Path) -> None:
        """Keeps this listing for offline mounts."""
        other = sqlite3.connect(path)
        try:
            with self._lock:
                self._db.backup(other)
        finally:
            other.close()

    def copy_from(self, path: Path) -> None:
        other = sqlite3.connect(path)
        try:
            with self._lock:
                other.backup(self._db)
        finally:
            other.close()

    def remove(self) -> None:
        self.close()
        self.path.unlink(missing_ok=True)

    def node(self, ino: int) -> Node | None:
        with self._lock:
            row = self._db.execute("SELECT parent, name, kind, size, version, path FROM nodes WHERE ino=?", (ino,)).fetchone()
        if row is None:
            return None
        parent, name, kind, size, version, path = row
        return Node(ino, parent or ROOT, name, kind, size, entry_of(path, size, version) if kind == FILE else None)

    def lookup(self, parent: int, name: str) -> int | None:
        with self._lock:
            row = self._db.execute("SELECT ino FROM nodes WHERE parent=? AND name=?", (parent, name)).fetchone()
        return None if row is None else int(row[0])

    def readdir(self, ino: int, offset: int = 0, count: int = 1 << 30) -> list[tuple[str, int, str]]:
        with self._lock:
            rows = self._db.execute("SELECT name, ino, kind FROM nodes WHERE parent=? ORDER BY name LIMIT ? OFFSET ?",
                                    (ino, min(count, 1 << 40), offset)).fetchall()
        return [(str(r[0]), int(r[1]), str(r[2])) for r in rows]

    def files(self) -> list[tuple[str, int, str]]:
        with self._lock:
            return [(str(r[0]), int(r[1]), str(r[2])) for r in
                    self._db.execute("SELECT path, size, version FROM nodes WHERE kind=?", (FILE,))]

    def total_size(self) -> int:
        with self._lock:
            return int(self._db.execute("SELECT COALESCE(SUM(size), 0) FROM nodes").fetchone()[0])

    def __len__(self) -> int:
        with self._lock:
            return int(self._db.execute("SELECT COUNT(*) FROM nodes").fetchone()[0])

    def close(self) -> None:
        with self._lock:
            self._db.close()
