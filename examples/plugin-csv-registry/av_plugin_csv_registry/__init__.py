"""A folder with `registry.csv` (`version,file,comment`): each version becomes one revision holding its model file."""
from __future__ import annotations

import csv
import hashlib
from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO

from av_plugin_sdk import Damaged, Detection, Field, FileItem, Inspection, NotFound, Revision, Scope, Source


class CsvRegistrySource(Source):
    MAPPING = (
        Field("version", "AV revision"),
        Field("comment", "commit message"),
        Field("file", "AV file"),
    )

    root: Path

    def detect(self, location: str) -> Detection | None:
        return Detection(platform="csv-registry", location=location) if (Path(location) / "registry.csv").is_file() else None

    def _rows(self) -> list[dict[str, str]]:
        with open(self.root / "registry.csv", encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        if not all(row.get("version") and row.get("file") for row in rows):
            raise Damaged("every row of registry.csv needs a version and a file")
        return rows

    def _path(self, name: str) -> Path:
        path = (self.root / name).resolve()
        if not path.is_relative_to(self.root) or not path.is_file():
            raise Damaged(f"{name} is not a file of the registry")
        return path

    def inspect(self, location: str, scope: Scope) -> Inspection:
        self.root = Path(location).resolve()
        if not (self.root / "registry.csv").is_file():
            raise NotFound(f"{location} holds no registry.csv")
        rows = self._rows()
        return Inspection(platform="csv-registry", location=location, revisions=len(rows), files=len(rows),
                          bytes=sum(self._path(row["file"]).stat().st_size for row in rows))

    def revisions(self, scope: Scope, after: str | None = None) -> Iterator[Revision]:
        rows = self._rows()
        ids = [row["version"] for row in rows]
        start = ids.index(after) + 1 if after in ids else 0
        for at in range(start, len(rows)):
            yield Revision(id=ids[at], parents=(ids[at - 1],) if at else (), message=rows[at].get("comment") or ids[at],
                           refs=("heads/main",) if at == len(rows) - 1 else ())

    def files(self, revision: str) -> Iterator[FileItem]:
        row = next((r for r in self._rows() if r["version"] == revision), None)
        if row is None:
            raise NotFound(f"there is no version {revision}")
        path = self._path(row["file"])
        yield FileItem(path="model" + path.suffix, size=path.stat().st_size, key=row["file"],
                       hashes={"sha256": hashlib.sha256(path.read_bytes()).hexdigest()})

    def open(self, item: FileItem, offset: int = 0) -> BinaryIO:
        handle = open(self._path(item.key or item.path), "rb")
        handle.seek(offset)
        return handle
