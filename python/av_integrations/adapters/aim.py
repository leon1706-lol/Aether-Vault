"""An Aim repository, read with the user's own `aim` package (Linux, macOS, WSL). Aim shows runs only after building an
index inside the repository, so a temporary copy is indexed and the source stays as it was."""
from __future__ import annotations

import json
import re
import shutil
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, ClassVar

from av_plugin_sdk.errors import NotFound, Unsupported
from av_plugin_sdk.mapping import Field
from av_plugin_sdk.types import Detection, FileItem, RunRecord, Scope, Warn

from .runsource import RunSource, local_item, series_of

_MEDIA = {"images": ("get_image_sequence", "format"), "audios": ("get_audio_sequence", "format")}
_KINDS = ("texts", "images", "audios", "figures", "distributions")


def _time(seconds: Any) -> str:
    if not seconds:
        return ""
    return datetime.fromtimestamp(float(seconds), timezone.utc).isoformat().replace("+00:00", "Z")


def _label(name: str, context: dict[str, Any]) -> str:
    """One name per series: Aim tells series of one name apart by their context."""
    return name + ("/" + ",".join(f"{k}={v}" for k, v in sorted(context.items())) if context else "")


def _safe(text: str) -> str:
    return re.sub(r"[^\w.=,-]+", "_", text).strip(".") or "_"


def _library() -> tuple[Any, Any]:
    try:
        import aim
        from aim.storage.context import Context
    except ImportError as error:
        raise Unsupported("reading an Aim repository needs the `aim` package (Linux, macOS or WSL)",
                          next_step="Run `pip install aim` there, then the command again.") from error
    return aim, Context


class AimSource(RunSource):
    """Aim repositories: runs, parameters and metrics."""

    PLATFORM = "aim"
    VERSION = "1.0.0"
    LEVEL = 3
    TESTED = "real"
    SUMMARY = "Aim: runs, parameters, metric series, tags, texts, images and audio"
    CHECKED_AGAINST = ("https://aimstack.readthedocs.io/en/latest/ref/sdk.html", "2026-12-28")
    MAPPING: ClassVar[tuple[Field, ...]] = (
        Field("run", "run"), Field("parameters", "run.params"), Field("tags", "run.tags"),
        Field("metric series", "run.metrics", "lossy", "the context becomes part of the name"),
        Field("texts, images, audio", "run.artifacts", "lossy", "texts become JSON lines"), Field("terminal output", "run.artifacts"),
        Field("figures and distributions", kind="not-mapped"), Field("system metrics of the machine", "run.metrics"),
        Field("dashboards and reports", kind="not-mapped"),
    )

    _repo: Any = None
    _folder: Path | None = None

    def _find(self, location: str) -> Path | None:
        path = Path(location)
        for candidate in (path, path / ".aim"):
            if candidate.name == ".aim" and (candidate / "VERSION").is_file():
                return candidate.resolve()
        return None

    def detect(self, location: str) -> Detection | None:
        found = self._find(location)
        return Detection("aim", str(found.parent)) if found else None

    def _open_location(self, location: str) -> str:
        found = self._find(location)
        if not found:
            raise NotFound(f"{location} holds no Aim repository (a `.aim` folder)")
        aim, _ = _library()
        work = self.context.temporary_folder() / "aim"
        shutil.rmtree(work, ignore_errors=True)
        shutil.copytree(found, work / "copy" / ".aim")
        self._repo = aim.Repo(str(work / "copy"))
        self._repo._recreate_index()  # what `aim storage reindex` runs; there is no public call for it
        self._folder, self.root = work, work / "files"
        self.root.mkdir(parents=True)
        return str(found.parent)

    def _runs(self, scope: Scope) -> Iterator[RunRecord]:
        aim, context_type = _library()
        runs = [aim.Run(identifier, repo=self._repo, read_only=True) for identifier in self._repo.list_all_runs()]
        for run in sorted(runs, key=lambda r: (r.creation_time or 0, r.hash)):
            yield self._record(run, context_type)

    def _record(self, run: Any, context_type: Any) -> RunRecord:
        try:
            params = run[...]
        except KeyError:  # a run that only tracked values
            params = {}
        values: dict[str, list[tuple[int, Any, str]]] = {}
        for sequence in run.metrics():
            steps, (found, _, stamps) = sequence.data.items_list()
            values[_label(sequence.name, sequence.context.to_dict())] = [
                (step, value, _time(stamp)) for step, value, stamp in zip(steps, found, stamps)]
        metrics, unplotted = series_of(values)
        name = str(run.name or "")
        extra = self._extra(unplotted=unplotted, artifacts_uri=getattr(run, "artifacts_uri", None))
        return RunRecord(
            run.hash, "" if name == f"Run: {run.hash}" else name, str(run.experiment or ""),
            "running" if run.active else "finished", _time(run.creation_time), _time(run.end_time), params,
            {str(tag): "true" for tag in run.tags}, metrics, self._files(run, context_type), extra=extra)

    def _write(self, relative: str, data: bytes) -> FileItem:
        assert self.root is not None
        path = self.root / relative
        number = 1
        while path.exists():
            number += 1
            path = self.root / f"{relative}.{number}"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return local_item(self.root, path, path.relative_to(self.root).as_posix())

    def _files(self, run: Any, context_type: Any) -> tuple[FileItem, ...]:
        assert self.root is not None
        shutil.rmtree(self.root / run.hash, ignore_errors=True)
        info = run.collect_sequence_info(sequence_types=_KINDS, skip_last_value=True)
        items = []
        for kind in _KINDS:
            for entry in info.get(kind) or []:
                name, context = str(entry["name"]), dict(entry.get("context") or {})
                label = _safe(_label(name, context).replace("/", "."))
                if kind == "texts":
                    steps, (found, *_) = run.get_text_sequence(name, context_type(context)).data.items_list()
                    lines = [json.dumps({"step": s, "text": v.data}) for s, v in zip(steps, found)]
                    items.append(self._write(f"{run.hash}/texts/{label}.jsonl", ("\n".join(lines) + "\n").encode()))
                elif kind in _MEDIA:
                    getter, attribute = _MEDIA[kind]
                    steps, (found, *_) = getattr(run, getter)(name, context_type(context)).data.items_list()
                    for step, value in zip(steps, found):
                        ending = _safe(str(getattr(value, attribute, "") or "bin").lower())
                        items.append(self._write(f"{run.hash}/{kind}/{label}/{int(step)}.{ending}",
                                                 bytes(value.storage["data"].load())))
                else:
                    self.warnings.append(Warn("not-copied", f"Aim {kind} are not copied", f"{run.hash}/{name}"))
        logs = run.get_terminal_logs()
        if logs is not None:
            lines = [str(line.data) for line in logs.values.values_list()]
            items.append(self._write(f"{run.hash}/terminal.log", ("\n".join(lines) + "\n").encode()))
        return tuple(items)

    def close(self) -> None:
        if self._repo is not None:
            self._repo.close()
            self._repo = None
        if self._folder is not None:
            shutil.rmtree(self._folder, ignore_errors=True)
            self._folder = None
