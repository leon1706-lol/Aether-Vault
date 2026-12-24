"""Training data read straight from an `av://` address: nothing is unpacked to disk, and the cache limit holds however large
the data is. `open_dataset` gives the files of a folder, or the samples of WebDataset-style `.tar` shards."""
from __future__ import annotations

import io
import os
import tarfile
from collections.abc import Iterable, Iterator
from typing import Any

from av_driver import api
from av_driver.errors import DriverError
from av_sdk import storage


def share(count: int, rank: int, world: int, worker: int, workers: int) -> range:
    """Which of `count` items this loader worker of this training process reads: every item belongs to exactly one."""
    return range(rank * workers + worker, count, world * workers)


def process_place() -> tuple[int, int]:
    """(rank, world size) as the usual launchers (torchrun, Accelerate) export them."""
    return int(os.environ.get("RANK", 0)), int(os.environ.get("WORLD_SIZE", 1))


class _Stream(io.RawIOBase):
    """A file of the version as a forward-only stream, one verified block at a time."""

    def __init__(self, blocks: Iterator[bytes]) -> None:
        self._blocks, self._left = blocks, memoryview(b"")

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int:
        while not self._left:
            following = next(self._blocks, None)
            if following is None:
                return 0
            self._left = memoryview(following)
        count = min(len(buffer), len(self._left))
        buffer[:count] = self._left[:count]
        self._left = self._left[count:]
        return count


class _Source:
    """An address pinned at construction. A copy made for a worker process opens the same commit again."""

    def __init__(self, url: str, repo: str | None = None, suffixes: Iterable[str] = (), require_pinned: bool = False) -> None:
        self._opened: Any = api.open_address(url, repo, None, require_pinned)
        self.url, self.repo, self.suffixes = self._opened.pinned, repo, tuple(s.lower() for s in suffixes)
        self.names = [e.path for e in self._entries()]

    def _entries(self) -> list[storage.FileEntry]:
        return [e for e in self.opened.files() if not self.suffixes or e.path.lower().endswith(self.suffixes)]

    @property
    def opened(self) -> Any:
        if self._opened is None:
            self._opened = api.open_address(self.url, self.repo)
        return self._opened

    def __getstate__(self) -> dict[str, Any]:
        return {**self.__dict__, "_opened": None, "_files": None}

    def _file(self, index: int) -> storage.FileEntry:
        found = self.opened.version.snapshot.files[self.names[index]]
        assert isinstance(found, storage.FileEntry)
        return found

    def _relative(self, path: str) -> str:
        base = self.opened.path
        return path[len(base) + 1:] if base and path.startswith(base + "/") else path

    def close(self) -> None:
        if self._opened is not None:
            self._opened.close()
            self._opened = None

    def __enter__(self) -> _Source:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


class Files(_Source):
    """Item `i` is (name inside the folder, content). Iterating gives this process's share; `__getitem__` any item."""

    def __len__(self) -> int:
        return len(self.names)

    def __getitem__(self, index: int) -> tuple[str, bytes]:
        entry = self._file(index)
        return self._relative(entry.path), self.opened.version.read(entry)

    def __iter__(self) -> Iterator[tuple[str, bytes]]:
        return self.iterate(*process_place())

    def iterate(self, rank: int = 0, world: int = 1, worker: int = 0, workers: int = 1) -> Iterator[tuple[str, bytes]]:
        for index in share(len(self), rank, world, worker, workers):
            yield self[index]

    def prefetch(self, indexes: Iterable[int]) -> int:
        """Starts downloading what these items need, without waiting; the number of pieces asked for."""
        version = self.opened.version
        pieces = {p.digest: p.size for i in indexes for p in self._file(i).pieces}
        missing = {digest: size for digest, size in pieces.items() if not version.service.know(digest)}
        version.service.warm(missing)
        return len(missing)


class Shards(_Source):
    """Samples of `.tar` shards, as WebDataset reads them: members that share a name up to the first dot form one sample
    {"__key__": name, "jpg": bytes, "cls": bytes, ...}. Shards are read front to back and shared among workers and ranks."""

    def __iter__(self) -> Iterator[dict[str, Any]]:
        return self.iterate(*process_place())

    def iterate(self, rank: int = 0, world: int = 1, worker: int = 0, workers: int = 1) -> Iterator[dict[str, Any]]:
        for index in share(len(self.names), rank, world, worker, workers):
            yield from self.samples(index)

    def samples(self, index: int) -> Iterator[dict[str, Any]]:
        """The samples of one shard, front to back."""
        yield from self._samples(self._file(index))

    def _samples(self, entry: storage.FileEntry) -> Iterator[dict[str, Any]]:
        sample: dict[str, Any] = {}
        stream = io.BufferedReader(_Stream(self.opened.version.blocks(entry)), 1 << 16)
        try:
            with tarfile.open(fileobj=stream, mode="r|") as archive:
                for member in archive:
                    if not member.isfile():
                        continue
                    folder, _, base = member.name.rpartition("/")
                    stem, _, extension = base.partition(".")
                    key = f"{folder}/{stem}" if folder else stem
                    if sample and sample["__key__"] != key:
                        yield sample
                        sample = {}
                    handle = archive.extractfile(member)
                    assert handle is not None
                    sample.setdefault("__key__", key)
                    sample[extension] = handle.read()
        except tarfile.TarError as error:
            raise DriverError("validation", f"'{entry.path}' is not a readable tar shard: {error}") from error
        if sample:
            yield sample


def open_dataset(url: str, *, repo: str | None = None, suffixes: Iterable[str] = (), require_pinned: bool = False) -> Files | Shards:
    """Shards when every file at the address is a `.tar`, else the files themselves."""
    files = Files(url, repo, suffixes, require_pinned)
    if files.names and all(name.lower().endswith(".tar") for name in files.names):
        files.close()
        return Shards(files.url, repo, suffixes)
    return files
