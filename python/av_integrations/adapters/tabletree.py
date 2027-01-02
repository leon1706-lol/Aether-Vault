"""The files of a table: a local folder or a bucket, read the same way."""
from __future__ import annotations

import io
import os
from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO

from av_integrations import remotes_io
from av_plugin_sdk.context import Context
from av_plugin_sdk.errors import Damaged, NotFound, PluginError
from av_plugin_sdk.testing import safe_path

from .storage import SCHEMES, StorageSource

MAX_METADATA = 256 * 1024 * 1024


class Tree:
    """`{relative path: size}` of everything below one folder or prefix, and the files themselves."""

    def __init__(self, location: str, context: Context) -> None:
        scheme, separator, _ = location.partition("://")
        self.store: StorageSource | None = None
        self.root = Path()
        if separator and scheme in SCHEMES:
            self.store = StorageSource(context)
            self.store._connect(location)
            listed = {entry.path: entry for entry in self.store._objects()}
            self.entries: dict[str, remotes_io.Entry] = listed
            self.sizes = {path: entry.size for path, entry in listed.items()}
            self.location = location.rstrip("/")
            return
        root = Path(location)
        if not root.is_dir():
            raise NotFound(f"the folder {location} is not there")
        self.root = root.resolve()
        self.location = str(self.root)
        self.entries, self.sizes = {}, {}
        for folder, names, files in os.walk(self.root):
            names[:] = [n for n in names if not os.path.islink(os.path.join(folder, n))]
            for name in files:
                path = Path(folder) / name
                if not path.is_symlink():
                    self.sizes[path.relative_to(self.root).as_posix()] = path.stat().st_size

    def open(self, path: str, offset: int = 0) -> BinaryIO:
        if not safe_path(path) or path not in self.sizes:
            raise NotFound(f"{path} is not there")
        if self.store is None:
            handle = open(self.root / path, "rb")
            handle.seek(offset)
            return handle
        entry = self.entries[path]
        source = self.store._store()

        def parts() -> Iterator[bytes]:
            at = offset
            while at < entry.size:
                try:
                    block = source.read(path, entry.version, at, min(1 << 22, entry.size - at))
                except remotes_io.SourceError as error:
                    raise PluginError(str(error)) from error
                if not block:
                    raise Damaged(f"{path} ended early")
                at += len(block)
                yield block

        return io.BufferedReader(_Blocks(parts()))

    def read(self, path: str) -> bytes:
        if self.sizes.get(path, 0) > MAX_METADATA:
            raise Damaged(f"{path} is too large for a metadata file")
        with self.open(path) as handle:
            return handle.read()


class _Blocks(io.RawIOBase):
    def __init__(self, parts: Iterator[bytes]) -> None:
        self.parts, self.rest = parts, b""

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: bytearray | memoryview) -> int:  # type: ignore[override]
        if not self.rest:
            self.rest = next(self.parts, b"")
        size = min(len(buffer), len(self.rest))
        buffer[:size], self.rest = self.rest[:size], self.rest[size:]
        return size
