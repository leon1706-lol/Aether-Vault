"""Trackers that keep everything on this computer: Trackio (SQLite), Sacred (file observer folders) and Guild AI (run
folders). Read only."""
from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any, ClassVar

from av_plugin_sdk.errors import Damaged, NotFound
from av_plugin_sdk.mapping import Field, timestamp
from av_plugin_sdk.testing import safe_path
from av_plugin_sdk.types import Detection, FileItem, RunRecord, Scope, Warn

from ..core.limits import load_json
from ..core.yamlfile import load_yaml
from .runsource import RunSource, inside, local_item, series_of
from .tfevents import Logs, Truncated, records

_SMALL = 64 * 1024 * 1024


def _read(path: Path, limit: int = _SMALL) -> bytes:
    with open(path, "rb") as handle:
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise Damaged(f"{path.name} is too large")
    return data


def _json(path: Path) -> dict[str, Any]:
    found = load_json(_read(path)) if path.is_file() else {}
    return found if isinstance(found, dict) else {}


class _Folder(RunSource):
    """A tracker whose data is one folder."""

    def _found(self, root: Path) -> list[Any]:
        raise NotImplementedError

    def detect(self, location: str) -> Detection | None:
        root = Path(location)
        return Detection(self.PLATFORM, str(root.resolve())) if root.is_dir() and self._found(root) else None

    def _open_location(self, location: str) -> str:
        if not self.detect(location):
            raise NotFound(f"{location} holds no {self.PLATFORM} data")
        self.root = Path(location).resolve()
        return str(self.root)

    def _below(self, path: Path, name: str) -> FileItem | None:
        """`path` as the file `name`, when it is a real file inside the opened folder."""
        assert self.root is not None
        if not safe_path(name) or not inside(self.root, path.relative_to(self.root).as_posix()):
            return None
        return local_item(self.root, path, name)

    def _tree(self, folder: Path, prefix: str = "", skip: tuple[str, ...] = ()) -> list[FileItem]:
        found = []
        for path in sorted(folder.rglob("*")):
            relative = path.relative_to(folder).as_posix()
            if path.is_symlink() or not path.is_file() or relative.startswith(skip):
                continue
            item = self._below(path, prefix + relative)
            if item:
                found.append(item)
        return found


class TrackioSource(_Folder):
    """Trackio projects and runs."""

    PLATFORM = "trackio"
    VERSION = "1.0.0"
    LEVEL = 3
    TESTED = "real"
    SUMMARY = "Trackio: projects, runs and metrics from its SQLite files"
    CHECKED_AGAINST = ("https://huggingface.co/docs/trackio", "2026-12-28")
    MAPPING: ClassVar[tuple[Field, ...]] = (
        Field("project", "run.experiment"), Field("run id and name", "run.id, run.name"), Field("config", "run.params"),
        Field("group", "run.tags"), Field("logged values", "run.metrics"), Field("media and artifacts", "files"),
        Field("text values", "run.extra.texts", "source-metadata"), Field("system metrics", kind="not-mapped"),
        Field("traces and alerts", kind="not-mapped"), Field("run status", kind="not-mapped"),
    )

    def _found(self, root: Path) -> list[Path]:
        found = []
        for path in sorted(root.glob("*.db")):
            with open(path, "rb") as handle:
                if handle.read(16) != b"SQLite format 3\0":
                    continue
            if {"configs", "metrics"} <= {row[0] for row in self._query(path, "SELECT name FROM sqlite_master")}:
                found.append(path)
        return found

    def _query(self, path: Path, sql: str, *values: Any) -> list[tuple[Any, ...]]:
        try:
            with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as database:
                return database.execute(sql, values).fetchall()
        except sqlite3.Error as error:
            raise Damaged(f"{path.name} cannot be read: {error}") from error

    def _runs(self, scope: Scope) -> Iterator[RunRecord]:
        assert self.root is not None
        for path in self._found(self.root):
            runs: dict[str, tuple[str, str]] = {}  # id -> (created, name)
            for run_id, name, when in self._query(path, "SELECT run_id, run_name, MIN(timestamp) FROM metrics GROUP BY run_id"):
                runs[run_id] = (str(when), str(name))
            configs = {}
            for run_id, name, config, when in self._query(path, "SELECT run_id, run_name, config, created_at FROM configs"):
                runs[run_id] = (str(when), str(name))
                configs[run_id] = load_json(config)
            first = True
            for run_id, (when, name) in sorted(runs.items(), key=lambda r: (r[1][0], r[0])):
                yield self._run(path, run_id, name, when, configs.get(run_id) or {}, first)
                first = False

    def _run(self, path: Path, run_id: str, name: str, when: str, config: dict[str, Any], first: bool) -> RunRecord:
        assert self.root is not None
        project = path.stem
        values: dict[str, list[tuple[int, Any, str]]] = {}
        texts: dict[str, int] = {}
        files: dict[str, FileItem] = {}
        rows = self._query(path, "SELECT step, timestamp, metrics FROM metrics WHERE run_id = ? ORDER BY id", run_id)
        for step, stamp, raw in rows:
            row = load_json(raw)
            for key, value in (row.items() if isinstance(row, dict) else ()):
                if isinstance(value, dict) and str(value.get("_type", "")).startswith("trackio."):
                    relative = str(value.get("file_path", "")).replace("\\", "/")
                    item = self._below(self.root / "media" / relative, f"media/{relative}") if relative else None
                    if item:
                        files[item.path] = item
                elif value == "NaN" or value == "Infinity" or value == "-Infinity":
                    values.setdefault(key, []).append((step, float(value), str(stamp)))
                elif isinstance(value, str):
                    texts[key] = texts.get(key, 0) + 1
                else:
                    values.setdefault(key, []).append((step, value, str(stamp)))
        for item in self._artifacts(path, run_id):
            files[item.path] = item
        if first:
            for item in self._tree(self.root / "media" / project / "files", "project-files/"):
                files[item.path] = item
        series, unplotted = series_of(values)
        params = {k: v for k, v in config.items() if not k.startswith("_")}
        tags = self._extra(group=str(config.get("_Group") or ""))
        return RunRecord(run_id, name, project, "", when, "", params, tags, series, tuple(files.values()), "", "",
                         self._extra(texts=texts, not_finite=unplotted,
                                     settings={k: v for k, v in config.items() if k.startswith("_") and v}))

    def _artifacts(self, path: Path, run_id: str) -> Iterator[FileItem]:
        if not self._query(path, "SELECT name FROM sqlite_master WHERE name = 'run_artifact_links'"):
            return
        assert self.root is not None
        rows = self._query(path, "SELECT a.name, v.version, v.manifest FROM run_artifact_links l "
                                 "JOIN artifact_versions v ON v.id = l.artifact_version_id "
                                 "JOIN artifacts a ON a.id = v.artifact_id WHERE l.run_id = ? ORDER BY l.id", run_id)
        for artifact, version, manifest in rows:
            for entry in load_json(manifest):
                digest = str(entry.get("digest", ""))
                if not (len(digest) == 64 and all(c in "0123456789abcdef" for c in digest)):
                    raise Damaged("an artifact names a digest that is not SHA-256")
                blob = self.root / "artifacts" / path.stem / "blobs" / "sha256" / digest[:2] / digest
                item = self._below(blob, f"artifacts/{artifact}-v{version}/{entry.get('path')}") if blob.is_file() else None
                if item is None:
                    self.warnings.append(Warn("artifacts-missing", "a file of an artifact is not there", str(artifact)))
                    continue
                yield FileItem(item.path, item.size, {"sha256": digest}, key=item.key)


class SacredSource(_Folder):
    """Sacred file-observer runs."""

    PLATFORM = "sacred"
    VERSION = "1.0.0"
    LEVEL = 2
    TESTED = "real"
    SUMMARY = "Sacred: the folders of its file observer"
    CHECKED_AGAINST = ("https://sacred.readthedocs.io/en/stable/observers.html", "2026-12-28")
    MAPPING: ClassVar[tuple[Field, ...]] = (
        Field("experiment and run number", "run.experiment, run.id"), Field("status", "run.status"),
        Field("start and stop time", "run.started, run.ended"), Field("config", "run.params"),
        Field("logged scalars", "run.metrics"), Field("source snapshot, artifacts, output", "files"),
        Field("repository commit", "run.commit"), Field("result, comment, host", "run.extra", "source-metadata"),
        Field("dashboards", kind="not-mapped"),
    )

    def _found(self, root: Path) -> list[Path]:
        return sorted((p for p in root.iterdir() if (p / "run.json").is_file() and (p / "config.json").is_file()),
                      key=lambda p: (len(p.name), p.name))

    def _runs(self, scope: Scope) -> Iterator[RunRecord]:
        assert self.root is not None
        for folder in self._found(self.root):
            run, metrics = _json(folder / "run.json"), _json(folder / "metrics.json")
            experiment = run.get("experiment") or {}
            values = {}
            for name, series in metrics.items():
                times = series.get("timestamps") or []
                values[name] = [(step, value, str(times[i]) if i < len(times) else "")
                                for i, (step, value) in enumerate(zip(series.get("steps") or [], series.get("values") or []))]
            plotted, unplotted = series_of(values)
            files = self._tree(folder)
            for source in experiment.get("sources") or []:
                name, stored = str(source[0]), str(source[1])
                item = self._below(self.root / stored, f"sources/{name}") if safe_path(stored) else None
                if item:
                    files.append(item)
                else:
                    self.warnings.append(Warn("source-missing", "a source file of the run is not there", folder.name))
            repositories = experiment.get("repositories") or [{}]
            yield RunRecord(folder.name, folder.name, str(experiment.get("name", "")), str(run.get("status", "")).lower(),
                            str(run.get("start_time", "")), str(run.get("stop_time", "")), _json(folder / "config.json"),
                            {}, plotted, tuple(files), "", str(repositories[0].get("commit", "")),
                            self._extra(result=run.get("result"), comment=(run.get("meta") or {}).get("comment"),
                                        host=(run.get("host") or {}).get("hostname"), not_finite=unplotted))


# `env` is the whole environment of the process that trained, keys and tokens included: it is never copied
_GUILD_SECRET = ".guild/attrs/env"


class GuildSource(_Folder):
    """Guild AI run folders."""

    PLATFORM = "guild"
    VERSION = "1.0.0"
    LEVEL = 2
    TESTED = "recorded"
    SUMMARY = "Guild AI: run folders"
    CHECKED_AGAINST = ("https://my.guild.ai/t/runs-reference/", "2026-12-28")
    MAPPING: ClassVar[tuple[Field, ...]] = (
        Field("run id and label", "run.id, run.name"), Field("operation", "run.experiment"), Field("flags", "run.params"),
        Field("start and stop time, exit status", "run.started, run.ended, run.status"),
        Field("TensorBoard scalars", "run.metrics"), Field("run files and output", "files"),
        Field("process environment", kind="not-mapped"), Field("Guild's own cache", kind="not-mapped"),
    )

    def _found(self, root: Path) -> list[Path]:
        for base in (root, root / "runs"):
            if base.is_dir():
                found = sorted(p for p in base.iterdir() if (p / ".guild" / "opref").is_file())
                if found:
                    return found
        return []

    def _attribute(self, folder: Path, name: str) -> Any:
        path = folder / ".guild" / "attrs" / name
        if not path.is_file():
            return None
        text = _read(path)
        return load_yaml(b"value: " + text.strip(), name).get("value") if name != "flags" else load_yaml(text, name)

    def _runs(self, scope: Scope) -> Iterator[RunRecord]:
        def micro(value: Any) -> str:
            return timestamp(int(value) / 1_000_000) if isinstance(value, int) else ""

        assert self.root is not None
        for folder in sorted(self._found(self.root), key=lambda p: (str(self._attribute(p, "started")), p.name)):
            opref = _read(folder / ".guild" / "opref").decode("utf-8", "replace").split()
            logs = Logs()
            for path in sorted((folder / ".guild").glob("events.out.tfevents.*")):
                with open(path, "rb") as handle:
                    try:
                        for record in records(handle, path.name):
                            logs.add(record)
                    except Truncated:
                        self.warnings.append(Warn("unfinished", "an event file ends inside a record", folder.name))
            values = {tag: [(step, value, timestamp(when) if when > 0 else "") for step, (value, when) in points.items()]
                      for tag, points in logs.scalars.items()}
            series, unplotted = series_of(values)
            status = self._attribute(folder, "exit_status")
            yield RunRecord(folder.name, str(self._attribute(folder, "label") or folder.name),
                            opref[-1] if opref else "",
                            "unfinished" if status is None else "finished" if status == 0 else "failed",
                            micro(self._attribute(folder, "started")), micro(self._attribute(folder, "stopped")),
                            self._attribute(folder, "flags") or {}, {}, series,
                            tuple(self._tree(folder, skip=(_GUILD_SECRET, "home/", ".guild/job-packages/"))), "", "",
                            self._extra(not_finite=unplotted))
