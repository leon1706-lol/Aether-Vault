"""What every experiment tracker shares: runs instead of revisions, choosing and resuming, and files confined to the
folder that was opened."""
from __future__ import annotations

import math
import os
from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path
from typing import Any, BinaryIO, ClassVar

from av_plugin_sdk.base import Source
from av_plugin_sdk.errors import NotFound
from av_plugin_sdk.types import FileItem, Inspection, MetricPoint, MetricSeries, Revision, RunRecord, Scope, Warn


def series_of(values: Mapping[str, Iterable[tuple[int, Any, str]]]) -> tuple[tuple[MetricSeries, ...], dict[str, int]]:
    """`{name: (step, value, time)}` as plottable series, and how many values per name are not finite numbers."""
    result, unplotted = [], {}
    for name, points in sorted(values.items()):
        finite, bad = [], 0
        for step, value, time in points:
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                bad += 1
            else:
                finite.append(MetricPoint(int(step), float(value), time))
        if bad:
            unplotted[name] = bad
        if finite:
            result.append(MetricSeries(name, tuple(sorted(finite, key=lambda p: p.step))))
    return tuple(result), unplotted


def inside(root: Path, relative: str) -> Path | None:
    """The file `relative` below `root`, or None when it is not there or would lead outside."""
    path = Path(os.path.realpath(root / relative))
    return path if Path(os.path.realpath(root)) in path.parents and path.is_file() else None


def local_item(root: Path, path: Path, name: str) -> FileItem:
    return FileItem(name, path.stat().st_size, key="file:" + path.relative_to(root).as_posix())


class RunSource(Source):
    """Subclasses give `_runs` (in a stable order) and set `root` when files are read from disk."""

    root: Path | None = None
    shown = ""
    warnings: list[Warn]
    PLATFORM: ClassVar[str] = ""

    def _open_location(self, location: str) -> str:
        """Prepare to read `location`; returns what to show. Raise NotFound when there is nothing."""
        raise NotImplementedError

    def _runs(self, scope: Scope) -> Iterator[RunRecord]:
        raise NotImplementedError

    def inspect(self, location: str, scope: Scope) -> Inspection:
        self.shown, self.warnings = self._open_location(location), []
        runs, files, total, experiments = 0, 0, 0, set()
        for run in self.runs(scope):
            runs += 1
            files += len(run.artifacts)
            total += sum(item.size for item in run.artifacts)
            experiments.add(run.experiment)
        return Inspection(self.PLATFORM, self.shown, runs=runs, files=files, bytes=total,
                          warnings=tuple(self.warnings), details={"experiments": sorted(experiments)})

    def revisions(self, scope: Scope, after: str | None = None) -> Iterator[Revision]:
        return iter(())

    def files(self, revision: str) -> Iterator[FileItem]:
        return iter(())

    def runs(self, scope: Scope, after: str | None = None) -> Iterator[RunRecord]:
        if not self.shown:
            raise NotFound(f"no {self.PLATFORM} source was opened")
        waiting = after is not None
        for run in self._runs(scope):
            if waiting:
                waiting = run.id != after
                continue
            if scope.select and not any(Path(n).match(p) for p in scope.select for n in (run.experiment, run.name) if n):
                continue
            if scope.since and run.started and run.started < scope.since:
                continue
            yield run

    def open(self, item: FileItem, offset: int = 0) -> BinaryIO:
        kind, _, value = item.key.partition(":")
        path = inside(self.root, value) if kind == "file" and self.root is not None else None
        if path is None:
            raise NotFound(f"{item.path} is not there")
        handle = open(path, "rb")
        handle.seek(offset)
        return handle

    def _extra(self, **found: Any) -> dict[str, Any]:
        return {key: value for key, value in found.items() if value}
