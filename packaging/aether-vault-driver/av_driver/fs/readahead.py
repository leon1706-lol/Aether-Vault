"""Fetching ahead of a mounted program: from how it reads, or from the pattern its workload names. Only the order and the
moment of downloads change; every byte served still goes through the verified read path."""
from __future__ import annotations

import bisect
import fnmatch
import posixpath
import threading
from typing import Any

from av_driver.cache.service import ObjectService
from av_driver.errors import DriverError
from av_driver.rules import admission, hints, readahead
from av_sdk.storage import FileEntry, Snapshot


class ReadAhead:
    def __init__(self, snapshot: Snapshot, service: ObjectService, budget: int, pattern: str | None = None,
                 shards: str | None = None) -> None:
        self.snapshot, self.service, self.budget, self.pattern, self.shards = snapshot, service, budget, pattern, shards
        self._runs: dict[str, tuple[int, int, int]] = {}  # path -> (where the last read ended, reads in a row, their bytes)
        self._asked: set[str] = set()
        self._passed: dict[str, int] = {}  # path -> pieces already marked as passed
        self._layouts: dict[str, tuple[Any, list[int], list[int]]] = {}
        self._lock = threading.Lock()

    def observe(self, entry: FileEntry, offset: int, length: int) -> None:
        """Called after a read was answered."""
        if self.budget <= 0 or self.pattern == hints.RANDOM or length <= 0:
            return
        with self._lock:
            first = entry.path not in self._runs
            end, reads, total = self._runs.get(entry.path, (-1, 0, 0))
            reads, total = (reads + 1, total + length) if offset == end else (1, length)
            self._runs[entry.path] = (offset + length, reads, total)
        window = readahead.window(True, False, reads, total, self.budget)
        offsets, sizes = self._layout(entry)
        position = bisect.bisect_right(offsets, offset + length - 1) - 1  # the piece the read ended in
        if self.pattern == hints.SEQUENTIAL:
            self._drop_behind(entry, max(0, position - 1))
        wanted = [entry.pieces[i] for i in hints.ahead(self.pattern, sizes, position + 1, window,
                                                       self.budget)]
        if self.pattern == hints.SHARD and first:
            following = self._next_shard(entry.path)
            if following is not None:
                sizes = [p.size for p in following.pieces]
                wanted += [following.pieces[i] for i in hints.ahead(hints.SHARD, sizes, 0, 0, self.budget)]
        self._fetch({p.digest: p.size for p in wanted if p.digest not in self._asked})

    def _layout(self, entry: FileEntry) -> tuple[list[int], list[int]]:
        """Where the pieces begin and how long they are; kept, because a file can have thousands and this runs at every read."""
        known = self._layouts.get(entry.path)
        if known is None or known[0] is not entry.pieces:
            known = (entry.pieces, [p.offset for p in entry.pieces], [p.size for p in entry.pieces])
            self._layouts[entry.path] = known
        return known[1], known[2]

    def _drop_behind(self, entry: FileEntry, upto: int) -> None:
        """What the reader has passed is the first to go when space is needed. Each piece is marked once per pass: marking
        all of them at every read cost more than the reading."""
        with self._lock:
            done = min(self._passed.get(entry.path, 0), upto)  # a reader that went back starts a new pass there
            self._passed[entry.path] = upto
        for piece in entry.pieces[done:upto]:
            self.service.cache.set_priority(piece.digest, -1)

    def _next_shard(self, path: str) -> FileEntry | None:
        folder, suffix = posixpath.dirname(path), posixpath.splitext(path)[1]
        family = sorted(other for other in self.snapshot.files
                        if (fnmatch.fnmatchcase(other, self.shards) if self.shards
                            else posixpath.dirname(other) == folder and posixpath.splitext(other)[1] == suffix))
        after = [other for other in family if other > path]
        return self.snapshot.files[after[0]] if path in family and after else None

    def _fetch(self, pieces: dict[str, int]) -> None:
        if not pieces:
            return
        self._asked.update(pieces)
        try:
            self.service.warm(pieces, admission.READAHEAD)
        except DriverError:  # the mount is going away: there is nothing to fetch ahead for
            pass
