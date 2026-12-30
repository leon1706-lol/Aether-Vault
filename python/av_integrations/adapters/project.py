"""A project folder that uses several systems: its Git or DVC history, then the runs of its experiment trackers, each
linked to the commit it names."""
from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from pathlib import Path
from typing import Any, BinaryIO, ClassVar

from av_plugin_sdk.base import Source
from av_plugin_sdk.errors import NotFound, PluginError
from av_plugin_sdk.mapping import Field
from av_plugin_sdk.types import Detection, FileItem, Inspection, Revision, Scope

from ..migration.runs import PREFIX, WithRuns
from ..rules.compose import join
from .dvc import DvcSource
from .git import GitSource
from .mlflow import MlflowSource
from .tensorboard import TensorBoardSource
from .weights import WandbSource

#: trackers and where each keeps its data below a project folder
TRACKERS: dict[str, tuple[type[Source], tuple[str, ...]]] = {
    "mlflow": (MlflowSource, ("mlruns", "mlflow.db")), "wandb": (WandbSource, ("wandb",)),
    "tensorboard": (TensorBoardSource, ("runs", "logs", "tb_logs", "lightning_logs")),
}
_MARK = "\x1f"


def systems(location: str, context: Any = None) -> tuple[str, list[tuple[str, str]]]:
    """(`git`, `dvc` or nothing, the trackers as `(name, where)`)."""
    root = Path(location)
    if not root.is_dir():
        return "", []
    primary = next((name for name, kind in (("dvc", DvcSource), ("git", GitSource))
                    if kind(context or _context(name)).detect(location)), "")
    found = []
    for name, (kind, places) in TRACKERS.items():
        for place in places:
            path = root / place
            if not path.exists():
                continue
            try:
                detected = kind(_context(name)).detect(str(path))
            except (PluginError, OSError):
                continue
            if detected:
                found.append((name, detected.location))
                break
    return primary, found


def _context(name: str) -> Any:
    from av_plugin_sdk.context import Context

    return Context(adapter=name)


class ProjectSource(Source):
    """A project folder: Git or DVC, with MLflow, Weights & Biases and TensorBoard runs."""

    VERSION = "1.0.0"
    SUMMARY = "A project folder that uses Git or DVC together with experiment trackers"
    LEVEL = 3
    TESTED = "real"
    MAPPING: ClassVar[tuple[Field, ...]] = (
        Field("Git or DVC history", "history"), Field("tracker runs", "runs"),
        Field("the commit a run names", "imported_from.extra"),
    )

    history: Source | None = None

    def detect(self, location: str) -> Detection | None:
        primary, trackers = systems(location)
        if not primary or not trackers:
            return None
        return Detection("project", str(Path(location).resolve()), details={"systems": [primary, *dict(trackers)]})

    def inspect(self, location: str, scope: Scope) -> Inspection:
        primary, trackers = systems(location)
        if not primary:
            raise NotFound(f"{location} has no Git history to join runs to")
        self.history = (DvcSource if primary == "dvc" else GitSource)(self.context)
        seen = self.history.inspect(location, scope)
        self.runsets: dict[str, WithRuns] = {}
        self._links: list[tuple[str, str, str]] = []
        self._unlinked = 0
        for name, where in trackers:
            tracker = WithRuns(TRACKERS[name][0](_context(name)), name)
            more = tracker.inner.inspect(where, scope)
            self.runsets[name] = tracker
            seen = dataclasses.replace(seen, platform="project", revisions=seen.revisions + more.revisions,
                                       files=seen.files + more.files, bytes=seen.bytes + more.bytes,
                                       warnings=seen.warnings + more.warnings)
        return dataclasses.replace(seen, location=str(Path(location).resolve()))

    def revisions(self, scope: Scope, after: str | None = None) -> Iterator[Revision]:
        assert self.history is not None
        history = list(self.history.revisions(scope))
        runs: list[tuple[str, Revision, str]] = []
        for name, tracker in self.runsets.items():
            for revision in tracker.revisions(scope):
                if revision.id.startswith(PREFIX):
                    runs.append((name, revision, tracker._runs[revision.id][0].commit))
        _items, links = join([r.id for r in history], [(name, r.id, commit) for name, r, commit in runs])
        self._links = [(f"{name}/{run}", run, commit) for name, run, commit in links]
        linked = {identifier: commit for identifier, _run, commit in self._links}
        self._unlinked = len(runs) - len(linked)
        found = history + [self._renamed(name, revision, linked) for name, revision, _ in runs]
        if after is not None:
            ids = [r.id for r in found]
            found = found[ids.index(after) + 1:] if after in ids else found
        return iter(found)

    @staticmethod
    def _renamed(name: str, revision: Revision, linked: dict[str, str]) -> Revision:
        identifier = f"{name}/{revision.id}"
        extra = {**revision.extra, **({"source_commit": linked[identifier]} if identifier in linked else {})}
        return dataclasses.replace(revision, id=identifier, parents=tuple(f"{name}/{p}" for p in revision.parents),
                                   extra=extra)

    def links(self) -> dict[str, Any]:
        """Which run belongs to which commit, as the runs themselves say."""
        return {"links": [{"run": identifier, "source_commit": commit} for identifier, _, commit in self._links],
                "unlinked": self._unlinked}

    def recorded(self) -> list[tuple[str, str, dict[str, Any]]]:
        return [(f"{name}/{revision}", folder, run) for name, tracker in self.runsets.items()
                for revision, folder, run in tracker.recorded()]

    def files(self, revision: str) -> Iterator[FileItem]:
        name, _, rest = revision.partition("/")
        if rest.startswith(PREFIX) and name in self.runsets:
            for item in self.runsets[name].files(rest):
                yield dataclasses.replace(item, key=f"{name}{_MARK}{item.key}")
            return
        assert self.history is not None
        yield from self.history.files(revision)

    def open(self, item: FileItem, offset: int = 0) -> BinaryIO:
        name, mark, key = item.key.partition(_MARK)
        if mark:
            return self.runsets[name].open(dataclasses.replace(item, key=key), offset)
        assert self.history is not None
        return self.history.open(item, offset)

    def close(self) -> None:
        for tracker in getattr(self, "runsets", {}).values():
            tracker.close()
        if self.history is not None:
            self.history.close()
