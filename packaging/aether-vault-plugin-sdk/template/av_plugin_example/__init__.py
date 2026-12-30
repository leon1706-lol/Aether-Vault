"""A folder as a source with one revision. The smallest complete adapter."""
from __future__ import annotations

import hashlib
from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO

from av_plugin_sdk import (Damaged, Detection, Field, FileItem, Inspection, NotFound, Revision, Scope, Source, Warn)


class FolderSource(Source):
    MAPPING = (
        Field("file content", "AV file"),
        Field("relative path", "AV path"),
        Field("modification time", "", "not-mapped", "a folder has no history"),
    )

    root: Path

    def detect(self, location: str) -> Detection | None:
        return Detection(platform="folder", location=location) if Path(location).is_dir() else None

    def inspect(self, location: str, scope: Scope) -> Inspection:
        self.root = Path(location).resolve()
        if not self.root.is_dir():
            raise NotFound(f"{location} is not a folder")
        items = list(self.files("snapshot"))
        links = tuple(Warn("link", "links are not followed", p.name) for p in self.root.rglob("*") if p.is_symlink())
        return Inspection(platform="folder", location=location, revisions=1, files=len(items),
                          bytes=sum(item.size for item in items), warnings=links)

    def revisions(self, scope: Scope, after: str | None = None) -> Iterator[Revision]:
        if after != "snapshot":
            yield Revision(id="snapshot", message=f"Folder {self.root.name}", refs=("heads/main",))

    def files(self, revision: str) -> Iterator[FileItem]:
        for path in sorted(self.root.rglob("*")):
            self.context.check_cancelled()
            if not path.is_file() or path.is_symlink():
                continue
            digest = hashlib.sha256()
            with open(path, "rb") as handle:
                for block in iter(lambda: handle.read(1024 * 1024), b""):
                    digest.update(block)
            yield FileItem(path=path.relative_to(self.root).as_posix(), size=path.stat().st_size,
                           hashes={"sha256": digest.hexdigest()})

    def open(self, item: FileItem, offset: int = 0) -> BinaryIO:
        path = (self.root / item.path).resolve()
        if not path.is_relative_to(self.root) or not path.is_file():
            raise Damaged(f"{item.path} is no longer a file of the folder")
        handle = open(path, "rb")
        handle.seek(offset)
        return handle

