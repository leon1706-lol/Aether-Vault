"""A tracker's runs as history: one commit per run on `imported-<platform>-<experiment>`, holding `runs/<id>/run.json`,
every metric point in `metrics.jsonl` and the artifacts. The last value of each metric is the commit's metric and the
commit is tagged `run:<id>`."""
from __future__ import annotations

import dataclasses
import hashlib
import io
import json
from collections.abc import Iterator
from typing import Any, BinaryIO

from av_plugin_sdk.base import Source
from av_plugin_sdk.mapping import metric_name
from av_plugin_sdk.types import FileItem, Inspection, Revision, RunRecord, Scope

from ..rules.refnames import flat_names

PREFIX = "run:"
#: `Revision.extra` keys the engine reads: add to the parent's files, the commit's metrics and tags
ADDITIVE, METRICS, TAGS = "av_additive", "av_metrics", "av_tags"


def _documents(run: RunRecord) -> dict[str, bytes]:
    record = {key: value for key, value in run.to_json().items() if key not in ("metrics", "artifacts")}
    lines = [json.dumps({"name": series.name, "step": p.step, "value": p.value, "time": p.time}, sort_keys=True)
             for series in run.metrics for p in series.points]
    return {"run.json": (json.dumps(record, indent=1, sort_keys=True, default=str) + "\n").encode(),
            "metrics.jsonl": "".join(line + "\n" for line in lines).encode()}


class WithRuns(Source):
    """A source's own revisions, then its runs."""

    def __init__(self, inner: Source, platform: str) -> None:
        super().__init__(inner.context)
        self.inner, self.platform = inner, platform
        self.VERSION = getattr(inner, "VERSION", "0")
        self._runs: dict[str, tuple[RunRecord, str]] = {}  # revision id -> the run and its folder
        self._originals: dict[str, FileItem] = {}
        self._scope = Scope()

    def inspect(self, location: str, scope: Scope) -> Inspection:
        self._scope = scope
        return self.inner.inspect(location, scope)

    def close(self) -> None:
        self.inner.close()

    def revisions(self, scope: Scope, after: str | None = None) -> Iterator[Revision]:
        yield from self.inner.revisions(scope, after)
        self._scope = scope
        found = self._read_runs()
        experiments: dict[str, list[RunRecord]] = {}
        for run in found:
            experiments.setdefault(run.experiment or "default", []).append(run)
        branches = flat_names([f"imported-{self.platform}-{name}" for name in experiments])
        for experiment, runs in experiments.items():
            parent: tuple[str, ...] = ()
            for number, run in enumerate(runs, 1):
                identifier = PREFIX + run.id
                branch = branches[f"imported-{self.platform}-{experiment}"]
                extra: dict[str, Any] = {
                    ADDITIVE: True, TAGS: [PREFIX + self._runs[identifier][1]], "experiment": experiment,
                    METRICS: {metric_name(s.name): s.points[-1].value for s in run.metrics if s.points},
                }
                yield Revision(identifier, parent, None, None, run.ended or run.started,
                               f"Run {run.name or run.id} of {experiment}",
                               (f"heads/{branch}",) if number == len(runs) else (), extra)
                parent = (identifier,)

    def _read_runs(self) -> list[RunRecord]:
        found = list(self.inner.runs(self._scope))
        folders = flat_names([run.id for run in found])
        self._runs = {PREFIX + run.id: (run, folders[run.id]) for run in found}
        return found

    def recorded(self) -> list[tuple[str, str, dict[str, Any]]]:
        """`(revision, folder, the run as the source says it)` of every run, for the meaning check."""
        if not self._runs:
            self._read_runs()
        return [(revision, folder, run.to_json()) for revision, (run, folder) in self._runs.items()]

    def files(self, revision: str) -> Iterator[FileItem]:
        if revision.startswith(PREFIX) and revision not in self._runs:
            self._read_runs()  # asked for one commit's files before the history was listed
        if revision not in self._runs:
            yield from self.inner.files(revision)
            return
        run, folder = self._runs[revision]
        for name, content in _documents(run).items():
            yield FileItem(f"runs/{folder}/{name}", len(content), {"sha256": hashlib.sha256(content).hexdigest()},
                           key=f"made:{revision}\0{name}")
        for item in run.artifacts:
            path = f"runs/{folder}/artifacts/{item.path}"
            self._originals[path] = item
            yield dataclasses.replace(item, path=path, key=item.key or f"at:{revision}\0{item.path}")  # a reference stays one

    def open(self, item: FileItem, offset: int = 0) -> BinaryIO:
        if item.key.startswith("made:"):
            revision, _, name = item.key[len("made:"):].partition("\0")
            return io.BytesIO(_documents(self._runs[revision][0])[name][offset:])
        return self.inner.open(self._originals.get(item.path, item), offset)
