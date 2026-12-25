"""An object source that asks the neighbours first."""
from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from av_driver.core import safemode, state
from av_driver.core.files import driver_home
from av_driver.peer import client, store
from av_sdk.storage import CancelToken, Capabilities, ObjectSource

_neighbours = client.Neighbours()


def active() -> bool:
    current = state.load()
    return "peer" in current["modules"] and state.may_start(current) and safemode.allows("peer") and bool(store.load()["peers"])


def scratch() -> Path:
    return driver_home() / "peer" / "incoming"


def pieces(path: Path, start: int = 0, end: int | None = None) -> Iterator[bytes]:
    """The bytes of `path` from `start` to `end`, a megabyte at a time."""
    with open(path, "rb") as handle:
        handle.seek(start)
        left = None if end is None else end - start
        while left is None or left > 0:
            block = handle.read(1 << 20 if left is None else min(1 << 20, left))
            if not block:
                return
            left = None if left is None else left - len(block)
            yield block


class Neighbourly(ObjectSource):
    """`inner` with the paired computers in front of it, for one project."""

    def __init__(self, inner: ObjectSource, project_id: str, neighbours: client.Neighbours | None = None) -> None:
        self.inner, self.project_id = inner, project_id
        self.neighbours = neighbours or _neighbours

    def capabilities(self) -> Capabilities:
        return self.inner.capabilities()

    def has(self, digest: str) -> bool:
        return self.inner.has(digest)

    def read(self, digest: str, start: int = 0, end: int | None = None, cancel: CancelToken | None = None) -> Iterator[bytes]:
        part = None if self._here(digest) else self.neighbours.fetch(self.project_id, digest, scratch())
        if part is None:
            yield from self.inner.read(digest, start, end, cancel)
            return
        try:
            yield from pieces(part, start, end)
        finally:
            part.unlink(missing_ok=True)

    def _here(self, digest: str) -> bool:
        return self.inner.capabilities().local and self.inner.has(digest)

    def fetch(self, digest: str, dest: Path, *, cancel: CancelToken | None = None,
              progress: Callable[[int], None] | None = None) -> Path:
        if not self._here(digest):
            part = self.neighbours.fetch(self.project_id, digest, scratch())
            if part is not None:
                dest.parent.mkdir(parents=True, exist_ok=True)
                size = part.stat().st_size
                part.replace(dest)
                if progress is not None:
                    progress(size)
                return dest
        return self.inner.fetch(digest, dest, cancel=cancel, progress=progress)

    def __getattr__(self, name: str) -> Any:  # local sources offer `local_path` and friends
        return getattr(self.inner, name)
