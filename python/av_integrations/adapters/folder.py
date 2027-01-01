"""A folder, disk or network share: its files as one revision. Nothing is written there."""
from __future__ import annotations

import datetime as dt
import hashlib
import os
from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO, ClassVar

from av_plugin_sdk.base import Source
from av_plugin_sdk.errors import NotFound
from av_plugin_sdk.mapping import Field
from av_plugin_sdk.types import Detection, FileItem, Inspection, Revision, Scope, Warn

from . import datasets


class FolderSource(Source):
    """A folder, disk or network share."""

    VERSION = "1.0.0"
    LEVEL = 1
    TESTED = "real"
    SUMMARY = "A folder, disk or network share"
    MAPPING: ClassVar[tuple[Field, ...]] = (Field("file content", "file"), Field("modification time", "imported_from.extra.modified"),
               Field("executable bit", "imported_from.extra.modes", "source-metadata"), Field("links", kind="not-mapped"),
               Field("owner and permissions", kind="not-mapped"),
               Field("COCO, YOLO and WebDataset sets", "imported_from.extra.datasets", "source-metadata"),
               Field("notebook kernel and packages", "imported_from.extra.notebooks", "source-metadata"))

    root: Path | None = None

    def detect(self, location: str) -> Detection | None:
        return Detection("folder", str(Path(location).resolve())) if os.path.isdir(location) else None

    def _scan(self, scope: Scope) -> tuple[list[tuple[str, int, int, str]], list[Warn]]:
        """`(path, size, mtime_ns, mode)` sorted by path, and what is left out."""
        from av_engine.ignore import iter_working_files

        root = self._root()
        files: list[tuple[str, int, int, str]] = []
        skipped: list[Warn] = []
        for path in iter_working_files(root, repo_root=root):
            rel = path.relative_to(root).as_posix()
            if path.is_symlink():
                skipped.append(Warn("link", "a link is not followed", rel))
                continue
            if scope.select and not any(path.relative_to(root).match(pattern) for pattern in scope.select):
                continue
            stat = path.stat()
            if scope.since and stat.st_mtime < dt.datetime.fromisoformat(scope.since).timestamp():
                continue
            mode = "exec" if os.name != "nt" and stat.st_mode & 0o111 else ""
            files.append((rel, stat.st_size, stat.st_mtime_ns, mode))
        return sorted(files), skipped

    def _root(self) -> Path:
        if self.root is None or not self.root.is_dir():
            raise NotFound(f"the folder {self.root} is not there")
        return self.root

    def inspect(self, location: str, scope: Scope) -> Inspection:
        self.root = Path(location).resolve()
        files, skipped = self._scan(scope)
        return Inspection("folder", str(self.root), refs=("heads/main",), revisions=1, files=len(files),
                          bytes=sum(size for _, size, _, _ in files),
                          warnings=tuple(skipped + datasets.describe(self.root, [p for p, _, _, _ in files])[1]))

    def _revision(self, files: list[tuple[str, int, int, str]]) -> Revision:
        digest = hashlib.sha256("".join(f"{p}\0{s}\0{m}\n" for p, s, m, _ in files).encode()).hexdigest()
        newest = max((m for _, _, m, _ in files), default=0)
        time = dt.datetime.fromtimestamp(newest / 1e9, dt.timezone.utc).isoformat()
        modes = {p: mode for p, _, _, mode in files if mode}
        described = datasets.describe(self._root(), [p for p, _, _, _ in files])[0]
        return Revision(f"snapshot-{digest[:16]}", time=time, message="Files of " + self._root().name,
                        refs=("heads/main",), extra={**({"modes": modes} if modes else {}), **described})

    def revisions(self, scope: Scope, after: str | None = None) -> Iterator[Revision]:
        files, _ = self._scan(scope)
        revision = self._revision(files)
        if after != revision.id:
            yield revision

    def files(self, revision: str) -> Iterator[FileItem]:
        files, _ = self._scan(Scope())
        for path, size, _, mode in files:
            yield FileItem(path, size, mode=mode)

    def open(self, item: FileItem, offset: int = 0) -> BinaryIO:
        handle = open(self._root() / item.path, "rb")
        handle.seek(offset)
        return handle
