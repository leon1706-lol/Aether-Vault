"""TensorBoard log folders: every folder with event files is a run. Scalars become metrics, hyperparameters become
parameters, and the event files themselves are always kept."""
from __future__ import annotations

import datetime as dt
import math
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any, BinaryIO, ClassVar

from av_plugin_sdk.base import Source
from av_plugin_sdk.errors import NotFound
from av_plugin_sdk.mapping import Field
from av_plugin_sdk.types import Detection, FileItem, Inspection, MetricPoint, MetricSeries, Revision, RunRecord, Scope

from .tfevents import Logs, Truncated, records

_MARK = ".tfevents."


def _time(seconds: float) -> str:
    return dt.datetime.fromtimestamp(seconds, dt.timezone.utc).isoformat() if seconds > 0 else ""


class TensorBoardSource(Source):
    """TensorBoard event files."""

    VERSION = "1.0.0"
    LEVEL = 2
    TESTED = "real"
    SUMMARY = "TensorBoard log folders"
    CHECKED_AGAINST = ("https://github.com/tensorflow/tensorboard/blob/master/tensorboard/summary/writer/record_writer.py", "2026-12-29")
    MAPPING: ClassVar[tuple[Field, ...]] = (
        Field("run folder", "run.id, run.name"), Field("scalars", "run.metrics"),
        Field("hyperparameters", "run.params"), Field("text", "run.extra.texts", "source-metadata"),
        Field("event files and files beside them", "run.artifacts"),
        Field("images, audio, histograms, graphs", "kept inside the event files", "source-metadata"),
    )

    root: Path | None = None

    def _folders(self, root: Path) -> list[Path]:
        found = set()
        for folder, names, files in os.walk(root):
            names[:] = sorted(n for n in names if not n.startswith(".") and not os.path.islink(os.path.join(folder, n)))
            if any(_MARK in name for name in files):
                found.add(Path(folder))
        return sorted(found, key=lambda p: p.relative_to(root).as_posix())

    def detect(self, location: str) -> Detection | None:
        root = Path(location)
        return Detection("tensorboard", str(root.resolve())) if root.is_dir() and self._folders(root) else None

    def _root(self) -> Path:
        if self.root is None or not self.root.is_dir():
            raise NotFound(f"the folder {self.root} is not there")
        return self.root

    def inspect(self, location: str, scope: Scope) -> Inspection:
        self.root = Path(location).resolve()
        folders = self._folders(self._root())
        if not folders:
            raise NotFound(f"{location} has no TensorBoard event files")
        files = [item for folder in folders for item in self._files(folder)]
        return Inspection("tensorboard", str(self.root), runs=len(folders), files=len(files),
                          bytes=sum(item.size for item in files))

    def revisions(self, scope: Scope, after: str | None = None) -> Iterator[Revision]:
        return iter(())

    def files(self, revision: str) -> Iterator[FileItem]:
        return iter(())

    def _files(self, folder: Path) -> list[FileItem]:
        """The files of one run: those in its folder; a subfolder is another run."""
        root = self._root()
        return [FileItem(path.name, path.stat().st_size, key=path.relative_to(root).as_posix())
                for path in sorted(folder.iterdir()) if path.is_file() and not path.is_symlink()]

    def _record(self, folder: Path) -> RunRecord:
        logs, unfinished = Logs(), []
        for path in sorted(p for p in folder.iterdir() if _MARK in p.name and p.is_file() and not p.is_symlink()):
            with open(path, "rb") as handle:
                try:
                    for record in records(handle, path.name):
                        logs.add(record)
                except Truncated:
                    unfinished.append(path.name)
        series, unplotted = [], {}
        for tag, points in sorted(logs.scalars.items()):
            finite = tuple(MetricPoint(step, value, _time(when))
                           for step, (value, when) in sorted(points.items()) if math.isfinite(value))
            if len(finite) != len(points):
                unplotted[tag] = len(points) - len(finite)
            series.append(MetricSeries(tag, finite))
        extra: dict[str, Any] = {}
        for key, found in (("texts", logs.texts), ("images", logs.images), ("not_finite", unplotted),
                           ("unfinished_files", unfinished)):
            if found:
                extra[key] = found
        root = self._root()
        name = folder.relative_to(root).as_posix() if folder != root else root.name
        return RunRecord(name, name, root.name, "", _time(logs.first), _time(logs.last), dict(logs.hparams), {},
                         tuple(series), tuple(self._files(folder)), extra=extra)

    def runs(self, scope: Scope, after: str | None = None) -> Iterator[RunRecord]:
        root, waiting = self._root(), after is not None
        for folder in self._folders(root):
            name = folder.relative_to(root).as_posix() if folder != root else root.name
            if waiting:
                waiting = name != after
                continue
            if scope.select and not any(Path(name).match(pattern) for pattern in scope.select):
                continue
            yield self._record(folder)

    def open(self, item: FileItem, offset: int = 0) -> BinaryIO:
        root = self._root()
        path = Path(os.path.realpath(root / item.key))
        if Path(os.path.realpath(root)) not in path.parents or not path.is_file():
            raise NotFound(f"{item.path} is not there")
        handle = open(path, "rb")
        handle.seek(offset)
        return handle
