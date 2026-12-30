"""MLflow: a local `mlruns` folder, a SQLite store or a tracking server, read-only. Runs with their parameters, every
metric point, tags, artifacts and registered model versions. MLflow itself is not needed."""
from __future__ import annotations

import math
import os
import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any, BinaryIO, ClassVar
from urllib.parse import unquote, urlsplit

from av_plugin_sdk.base import Source
from av_plugin_sdk.errors import Damaged, NotFound, PluginError, Unsupported
from av_plugin_sdk.mapping import Field, timestamp
from av_plugin_sdk.testing import safe_path
from av_plugin_sdk.types import Detection, FileItem, Inspection, MetricPoint, MetricSeries, Revision, RunRecord, Scope, Warn

from ..core.http import Http, stream_of
from ..core.yamlfile import load_yaml

_STATUS = {1: "RUNNING", 2: "SCHEDULED", 3: "FINISHED", 4: "FAILED", 5: "KILLED"}
_TEXT_LIMIT = 8 * 1024 * 1024


_MODEL_STATUS = {1: "PENDING", 2: "READY", 3: "FAILED"}
#: where a logged model's files go below the run that made it
LOGGED = "logged-models"


def _model_id(value: Any) -> str:
    found = str(value)
    if not safe_path(found) or "/" in found:
        raise Damaged("a logged model has a name that is not a plain id")
    return found


def _inside(root: Path, path: Path) -> Path | None:
    """`path` when it is below `root`: an address in a database must not reach other files of this computer."""
    real = Path(os.path.realpath(path))
    top = Path(os.path.realpath(root))
    return real if real == top or top in real.parents else None


def _local_path(uri: str) -> Path | None:
    parts = urlsplit(uri)
    if parts.scheme == "file":
        text = unquote(parts.path)
        if len(text) > 2 and text[0] == "/" and text[2] == ":":
            text = text[1:]
        elif parts.netloc:
            return None
        return Path(text)
    return Path(uri) if len(parts.scheme) <= 1 else None  # a bare path, also `C:\...`


class _Local:
    """Shared by the folder and the database store: artifacts are files below the store."""

    root: Path

    def _places(self, run: dict[str, Any]) -> list[Path]:
        """Where the run's artifacts would be if the store was moved as a whole."""
        run_id, experiment = str(run["run_id"]), str(run["experiment_id"])
        places = [base / experiment / run_id / "artifacts" for base in (self.root, self.root / "mlruns")]
        named = _local_path(run.get("artifact_uri") or "")
        if named and len(named.parts) > 3:  # <artifact root>/<run id>/artifacts
            places.append(self.root / named.parts[-3] / run_id / "artifacts")
        return places

    def folder_of(self, run: dict[str, Any]) -> Path | None:
        found = _local_path(run.get("artifact_uri") or "")
        for place in [found, *self._places(run)] if found else self._places(run):
            if place.is_dir() and _inside(self.root, place):
                return place
        return None

    def artifacts(self, run: dict[str, Any]) -> Iterator[FileItem]:
        folder = self.folder_of(run)
        if folder is not None:
            yield from self._walk(folder)

    def server_version(self) -> str:
        return ""  # a folder or database does not record which release wrote it

    def model_folder(self, model: dict[str, Any]) -> Path | None:
        """A logged model keeps its files beside the runs, not inside one."""
        experiment, identifier = str(model["experiment_id"]), _model_id(model["model_id"])
        places = [base / experiment / "models" / identifier / "artifacts" for base in (self.root, self.root / "mlruns")]
        named = _local_path(model.get("artifact_uri") or "")
        if named:
            places.insert(0, named)
            if len(named.parts) > 4:  # <artifact root>/models/<id>/artifacts
                places.append(self.root / named.parts[-4] / "models" / identifier / "artifacts")
        return next((place for place in places if place.is_dir() and _inside(self.root, place)), None)

    def model_files(self, model: dict[str, Any]) -> Iterator[FileItem]:
        folder = self.model_folder(model)
        if folder is not None:
            yield from self._walk(folder)

    def model_missing(self, model: dict[str, Any]) -> bool:
        return bool(model.get("artifact_uri")) and self.model_folder(model) is None

    def _walk(self, folder: Path) -> Iterator[FileItem]:
        for path in sorted(folder.rglob("*")):
            relative = path.relative_to(folder).as_posix()
            if path.is_file() and not path.is_symlink() and _inside(folder, path) and safe_path(relative):
                yield FileItem(relative, path.stat().st_size, key=f"file:{path}")

    def missing(self, run: dict[str, Any]) -> bool:
        """Artifacts that exist, or may exist, where they are not read. A run that logged none has no folder at all."""
        uri = run.get("artifact_uri") or ""
        if not uri or self.folder_of(run) is not None:
            return False
        named = _local_path(uri)
        if named is None or named.is_dir():
            return True
        return not any(place.parent.parent.is_dir() for place in self._places(run))

    def open(self, key: str, offset: int) -> BinaryIO:
        path = _inside(self.root, Path(key[len("file:"):]))
        if path is None or not path.is_file():
            raise NotFound("the artifact is not there")
        handle = open(path, "rb")
        handle.seek(offset)
        return handle


class _Folder(_Local):
    def __init__(self, root: Path) -> None:
        self.root = root

    def _meta(self, path: Path) -> dict[str, Any]:
        with open(path, "rb") as handle:
            return load_yaml(handle.read(_TEXT_LIMIT + 1), path.name)

    def experiments(self) -> list[dict[str, Any]]:
        found = []
        for folder in sorted(p for p in self.root.iterdir() if p.is_dir() and not p.name.startswith(".") and p.name != "models"):
            if (folder / "meta.yaml").is_file():
                meta = self._meta(folder / "meta.yaml")
                if meta.get("lifecycle_stage", "active") == "active":
                    found.append({"id": folder.name, "name": str(meta.get("name", folder.name))})
        return found

    def _values(self, folder: Path) -> dict[str, str]:
        result = {}
        for path in sorted(folder.rglob("*")) if folder.is_dir() else []:
            if path.is_file() and not path.is_symlink():
                with open(path, "rb") as handle:
                    result[path.relative_to(folder).as_posix()] = handle.read(_TEXT_LIMIT).decode("utf-8", "replace")
        return result

    def runs(self, experiment: str) -> list[dict[str, Any]]:
        result = []
        for folder in sorted((self.root / experiment).iterdir()):
            if not (folder / "meta.yaml").is_file():
                continue
            meta = self._meta(folder / "meta.yaml")
            if meta.get("lifecycle_stage", "active") != "active":
                continue
            result.append({
                "run_id": str(meta.get("run_id") or meta.get("run_uuid") or folder.name), "experiment_id": experiment,
                "name": str(meta.get("run_name") or ""),
                "status": _STATUS.get(int(meta["status"]), str(meta["status"])) if str(meta.get("status", "")).isdigit() else str(meta.get("status", "")),
                "start_time": meta.get("start_time"), "end_time": meta.get("end_time"),
                "artifact_uri": str(meta.get("artifact_uri") or ""), "folder": folder,
            })
        return result

    def params(self, run: dict[str, Any]) -> dict[str, str]:
        return self._values(run["folder"] / "params")

    def tags(self, run: dict[str, Any]) -> dict[str, str]:
        return self._values(run["folder"] / "tags")

    def metrics(self, run: dict[str, Any]) -> dict[str, list[tuple[int, float, int]]]:
        result = {}
        for name, text in self._values(run["folder"] / "metrics").items():
            points = []
            for line in text.splitlines():
                parts = line.split()
                try:
                    points.append((int(parts[2]) if len(parts) > 2 else 0, float(parts[1]), int(parts[0])))
                except (IndexError, ValueError) as error:
                    raise Damaged(f"the metric {name} of run {run['run_id']} cannot be read") from error
            result[name] = points
        return result

    def logged(self, experiment: str) -> list[dict[str, Any]]:
        result = []
        for path in sorted((self.root / experiment / "models").glob("*/meta.yaml")):
            meta, folder = self._meta(path), path.parent
            if meta.get("lifecycle_stage", "active") != "active":
                continue
            metrics: dict[str, list[tuple[int, float, int]]] = {}
            for name, text in self._values(folder / "metrics").items():
                for line in text.splitlines():
                    parts = line.split()
                    try:
                        metrics.setdefault(name, []).append((int(parts[2]), float(parts[1]), int(parts[0])))
                    except (IndexError, ValueError) as error:
                        raise Damaged(f"the metric {name} of a logged model cannot be read") from error
            status = meta.get("status")
            result.append({"model_id": _model_id(meta.get("model_id") or folder.name), "experiment_id": experiment,
                           "name": str(meta.get("name") or ""), "run_id": str(meta.get("source_run_id") or ""),
                           "status": _MODEL_STATUS.get(status, str(status)) if isinstance(status, int) else str(status),
                           "start_time": meta.get("creation_timestamp"), "artifact_uri": str(meta.get("artifact_location") or ""),
                           "params": self._values(folder / "params"), "tags": self._values(folder / "tags"),
                           "metrics": metrics})
        return result

    def versions(self) -> list[dict[str, Any]]:
        result = []
        for path in sorted(self.root.glob("models/*/version-*/meta.yaml")):
            meta = self._meta(path)
            version = str(meta.get("version"))
            # an alias is a file of the registered model that holds the version number
            aliases = [name for name, held in self._values(path.parent.parent / "aliases").items() if held.strip() == version]
            result.append({"name": str(meta.get("name")), "version": version, "run_id": str(meta.get("run_id") or ""),
                           "aliases": sorted(aliases)})
        return result


class _Sqlite(_Local):
    def __init__(self, database: Path) -> None:
        self.database, self.root = database, database.parent

    def _query(self, sql: str, *values: Any) -> list[sqlite3.Row]:
        try:
            connection = sqlite3.connect(self.database.resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
            try:
                connection.row_factory = sqlite3.Row
                return connection.execute(sql, values).fetchall()
            finally:
                connection.close()
        except sqlite3.DatabaseError as error:
            raise Damaged(f"{self.database.name} cannot be read as an MLflow database: {error}") from error

    def experiments(self) -> list[dict[str, Any]]:
        rows = self._query("SELECT experiment_id, name FROM experiments WHERE lifecycle_stage='active' ORDER BY experiment_id")
        return [{"id": str(r[0]), "name": r[1]} for r in rows]

    def runs(self, experiment: str) -> list[dict[str, Any]]:
        rows = self._query("SELECT run_uuid, name, status, start_time, end_time, artifact_uri FROM runs "
                           "WHERE experiment_id=? AND lifecycle_stage='active'", experiment)
        return [{"run_id": r[0], "experiment_id": experiment, "name": r[1] or "", "status": r[2], "start_time": r[3],
                 "end_time": r[4], "artifact_uri": r[5] or ""} for r in rows]

    def params(self, run: dict[str, Any]) -> dict[str, str]:
        return {r[0]: r[1] for r in self._query("SELECT key, value FROM params WHERE run_uuid=? ORDER BY key", run["run_id"])}

    def tags(self, run: dict[str, Any]) -> dict[str, str]:
        return {r[0]: r[1] for r in self._query("SELECT key, value FROM tags WHERE run_uuid=? ORDER BY key", run["run_id"])}

    def metrics(self, run: dict[str, Any]) -> dict[str, list[tuple[int, float, int]]]:
        result: dict[str, list[tuple[int, float, int]]] = {}
        for key, value, stamp, step, is_nan in self._query(
                "SELECT key, value, timestamp, step, is_nan FROM metrics WHERE run_uuid=? ORDER BY key, step, timestamp",
                run["run_id"]):
            result.setdefault(key, []).append((step or 0, math.nan if is_nan else value, stamp))
        return result

    def logged(self, experiment: str) -> list[dict[str, Any]]:
        if not self._query("SELECT 1 FROM sqlite_master WHERE type='table' AND name='logged_models'"):
            return []  # written by MLflow 2
        result = []
        for row in self._query("SELECT model_id, name, source_run_id, status, creation_timestamp_ms, artifact_location "
                               "FROM logged_models WHERE experiment_id=? AND lifecycle_stage='active' ORDER BY model_id",
                               experiment):
            metrics: dict[str, list[tuple[int, float, int]]] = {}
            for name, value, stamp, step in self._query(
                    "SELECT metric_name, metric_value, metric_timestamp_ms, metric_step FROM logged_model_metrics "
                    "WHERE model_id=? ORDER BY metric_name, metric_step, metric_timestamp_ms", row[0]):
                metrics.setdefault(name, []).append((step or 0, value, stamp))
            values = {table: {r[0]: r[1] for r in self._query(
                f"SELECT {table}_key, {table}_value FROM logged_model_{table}s WHERE model_id=?", row[0])}
                for table in ("param", "tag")}
            result.append({"model_id": _model_id(row[0]), "experiment_id": experiment, "name": row[1] or "",
                           "run_id": row[2] or "", "status": _MODEL_STATUS.get(row[3], str(row[3])), "start_time": row[4],
                           "artifact_uri": row[5] or "", "params": values["param"], "tags": values["tag"],
                           "metrics": metrics})
        return result

    def versions(self) -> list[dict[str, Any]]:
        aliases: dict[tuple[str, str], list[str]] = {}
        for name, alias, version in self._query("SELECT name, alias, version FROM registered_model_aliases ORDER BY alias"):
            aliases.setdefault((name, str(version)), []).append(alias)
        return [{"name": name, "version": str(version), "run_id": run_id or "", "aliases": aliases.get((name, str(version)), [])}
                for name, version, run_id in self._query(
                    "SELECT name, version, run_id FROM model_versions WHERE current_stage!='Deleted_Internal' "
                    "ORDER BY name, version")]


class _Server:
    API = "api/2.0/mlflow/"

    def __init__(self, http: Http) -> None:
        self.http = http

    def _call(self, endpoint: str, /, **params: Any) -> Any:
        return self.http.json(self.API + endpoint, params=params or None)

    def _paged(self, path: str, field: str, body: dict[str, Any]) -> Iterator[dict[str, Any]]:
        token, seen = "", set()
        while True:
            sent = {**body, **({"page_token": token} if token else {})}
            with self.http.request("POST", self.API + path, json=sent) as answer:
                page = answer.json()
            yield from page.get(field) or []
            token = page.get("next_page_token") or ""
            if not token:
                return
            if token in seen:
                raise Damaged("the server's pages never end")
            seen.add(token)

    def experiments(self) -> list[dict[str, Any]]:
        found = self._paged("experiments/search", "experiments", {"max_results": 1000})
        return sorted(({"id": str(e["experiment_id"]), "name": e.get("name", "")} for e in found), key=lambda e: e["id"])

    def runs(self, experiment: str) -> list[dict[str, Any]]:
        result = []
        for run in self._paged("runs/search", "runs", {"experiment_ids": [experiment], "max_results": 1000}):
            info, data = run.get("info", {}), run.get("data", {})
            result.append({
                "run_id": info["run_id"], "experiment_id": experiment, "name": info.get("run_name", ""),
                "status": info.get("status", ""), "start_time": info.get("start_time"), "end_time": info.get("end_time"),
                "artifact_uri": info.get("artifact_uri", ""),
                "params": {p["key"]: p.get("value", "") for p in data.get("params") or []},
                "tags": {t["key"]: t.get("value", "") for t in data.get("tags") or []},
                "latest": [m["key"] for m in data.get("metrics") or []],
            })
        return result

    def params(self, run: dict[str, Any]) -> dict[str, str]:
        found: dict[str, str] = run["params"]
        return found

    def tags(self, run: dict[str, Any]) -> dict[str, str]:
        found: dict[str, str] = run["tags"]
        return found

    def metrics(self, run: dict[str, Any]) -> dict[str, list[tuple[int, float, int]]]:
        result = {}
        for key in sorted(run["latest"]):
            points, token, seen = [], "", set()
            while True:
                page = self._call("metrics/get-history", run_id=run["run_id"], metric_key=key, max_results=25000,
                                  **({"page_token": token} if token else {}))
                points += [(int(m.get("step", 0)), float(m["value"]), int(m.get("timestamp", 0))) for m in page.get("metrics") or []]
                token = page.get("next_page_token") or ""
                if not token:
                    break
                if token in seen:
                    raise Damaged("the server's pages never end")
                seen.add(token)
            result[key] = sorted(points, key=lambda p: (p[0], p[2]))
        return result

    def artifacts(self, run: dict[str, Any]) -> Iterator[FileItem]:
        folders, listed = [""], {""}
        while folders:
            page = self._call("artifacts/list", run_id=run["run_id"], **({"path": folders[0]} if folders[0] else {}))
            parent = folders.pop(0)
            for entry in page.get("files") or []:
                path = entry.get("path", "")
                if not safe_path(path) or path == parent:
                    continue
                if entry.get("is_dir"):
                    if path in listed:
                        raise Damaged("the server's folders contain each other")
                    listed.add(path)
                    folders.append(path)
                else:
                    yield FileItem(path, int(entry.get("file_size") or 0), key=f"server:{run['run_id']}:{path}")

    def missing(self, run: dict[str, Any]) -> bool:
        return False

    def server_version(self) -> str:
        try:
            return self.http.bytes("version", 100).decode("utf-8", "replace").strip()
        except PluginError:
            return ""

    def logged(self, experiment: str) -> list[dict[str, Any]]:
        try:
            found = list(self._paged("logged-models/search", "models", {"experiment_ids": [experiment], "max_results": 50}))
        except NotFound:  # a server before MLflow 3 has no logged models
            return []
        result = []
        for entry in found:
            info, data = entry.get("info", {}), entry.get("data", {})
            metrics: dict[str, list[tuple[int, float, int]]] = {}
            for m in data.get("metrics") or []:
                metrics.setdefault(m["key"], []).append((int(m.get("step", 0)), float(m["value"]), int(m.get("timestamp", 0))))
            result.append({"model_id": _model_id(info["model_id"]), "experiment_id": experiment, "name": info.get("name", ""),
                           "run_id": info.get("source_run_id", ""),
                           "status": str(info.get("status", "")).removeprefix("LOGGED_MODEL_"),
                           "start_time": info.get("creation_timestamp_ms"), "artifact_uri": info.get("artifact_uri", ""),
                           "params": {p["key"]: p.get("value", "") for p in data.get("params") or []},
                           "tags": {t["key"]: t.get("value", "") for t in info.get("tags") or []}, "metrics": metrics})
        return sorted(result, key=lambda m: m["model_id"])

    def model_files(self, model: dict[str, Any]) -> Iterator[FileItem]:
        identifier, folders, listed = model["model_id"], [""], {""}
        while folders:
            parent = folders.pop(0)
            page = self._call(f"logged-models/{identifier}/artifacts/directories",
                              **({"artifact_directory_path": parent} if parent else {}))
            for entry in page.get("files") or []:
                path = entry.get("path", "")
                if not safe_path(path) or path == parent:
                    continue
                if entry.get("is_dir"):
                    if path in listed:
                        raise Damaged("the server's folders contain each other")
                    listed.add(path)
                    folders.append(path)
                else:
                    yield FileItem(path, int(entry.get("file_size") or 0), key=f"server:model/{identifier}:{path}")

    def model_missing(self, model: dict[str, Any]) -> bool:
        return False

    def open(self, key: str, offset: int) -> BinaryIO:
        _, owner, path = key.split(":", 2)
        if owner.startswith("model/"):
            return stream_of(self.http, f"ajax-api/2.0/mlflow/logged-models/{owner[len('model/'):]}/artifacts/files",
                             offset, params={"artifact_file_path": path})
        return stream_of(self.http, "get-artifact", offset, params={"path": path, "run_uuid": owner})

    def versions(self) -> list[dict[str, Any]]:
        result = []
        token, seen = "", {""}
        while True:
            page = self._call("model-versions/search", max_results=1000, **({"page_token": token} if token else {}))
            for version in page.get("model_versions") or []:
                result.append({"name": version.get("name", ""), "version": str(version.get("version", "")),
                               "run_id": version.get("run_id", ""), "aliases": list(version.get("aliases") or [])})
            token = page.get("next_page_token") or ""
            if not token:
                break
            if token in seen:
                raise Damaged("the server's pages never end")
            seen.add(token)
        # the search does not name aliases; each registered model does
        aliases: dict[tuple[str, str], list[str]] = {}
        for name in sorted({v["name"] for v in result}):
            model = self._call("registered-models/get", name=name).get("registered_model", {})
            for entry in model.get("aliases") or []:
                aliases.setdefault((name, str(entry.get("version"))), []).append(str(entry.get("alias")))
        for version in result:
            version["aliases"] = sorted(aliases.get((version["name"], version["version"]), version["aliases"]))
        return sorted(result, key=lambda v: (v["name"], v["version"]))


class MlflowSource(Source):
    """MLflow experiments, runs, metric history, artifacts and registered models."""

    VERSION = "1.0.0"
    LEVEL = 3
    TESTED = "real"
    SUMMARY = "MLflow: folder, SQLite store or tracking server"
    CHECKED_AGAINST = ("https://mlflow.org/docs/latest/rest-api.html", "2026-12-29")
    MAPPING: ClassVar[tuple[Field, ...]] = (
        Field("run id", "run.id", "source-metadata"), Field("run name", "run.name"), Field("experiment", "run.experiment"),
        Field("status", "run.status"), Field("start and end time", "run.started, run.ended"), Field("parameters", "run.params"),
        Field("metric history", "run.metrics"), Field("tags", "run.tags"), Field("artifacts", "files"),
        Field("parent run", "run.parent"), Field("git commit tag", "run.commit"),
        Field("registered model versions and aliases", "run.extra.model_versions", "source-metadata"),
        Field("logged models (MLflow 3)", "files and run.extra.logged_models", "source-metadata"),
        Field("metric values that are not numbers", "run.extra.not_finite", "lossy", "counted, not plotted"),
        Field("permissions and users", kind="not-mapped"), Field("traces and prompts", kind="not-mapped"),
    )

    store: Any = None

    def _choose(self, location: str) -> tuple[Any, str] | None:
        if location.startswith(("mlflow+http://", "mlflow+https://")):
            url = location[len("mlflow+"):]
            options = self.context.connection.options if self.context.connection else {}
            secret = self.context.connection.secret if self.context.connection else ""
            headers = {"Authorization": f"Bearer {secret}"} if secret else {}
            http = self.context.http or Http(url, headers=headers, allow_private=options.get("allow_private") == "true")
            return _Server(http), location
        path = Path(location)
        if path.is_file() and path.suffix in (".db", ".sqlite", ".sqlite3"):
            with open(path, "rb") as handle:
                if handle.read(16) != b"SQLite format 3\0":
                    return None
            store = _Sqlite(path.resolve())
            names = {r[0] for r in store._query("SELECT name FROM sqlite_master WHERE type='table'")}
            return (store, str(path.resolve())) if {"experiments", "runs", "metrics"} <= names else None
        if path.is_dir():
            for root in (path, path / "mlruns"):
                if root.is_dir() and any((p / "meta.yaml").is_file() and p.name.isdigit() for p in root.iterdir() if p.is_dir()):
                    return _Folder(root.resolve()), str(root.resolve())
        return None

    def detect(self, location: str) -> Detection | None:
        found = self._choose(location)
        return Detection("mlflow", found[1], needs_auth=found[1].startswith("mlflow+")) if found else None

    def inspect(self, location: str, scope: Scope) -> Inspection:
        found = self._choose(location)
        if not found:
            raise NotFound(f"{location} is not an MLflow folder, database or server (write a server as mlflow+https://...)")
        self.store, shown = found
        runs, files, total, warnings = 0, 0, 0, []
        for run in self.runs(scope):
            runs += 1
            files += len(run.artifacts)
            total += sum(item.size for item in run.artifacts)
            if run.extra.get("artifacts_missing"):
                warnings.append(Warn("artifacts-missing", "the artifacts of a run are not below the store", run.id))
        names = tuple(e["name"] for e in self.store.experiments())
        return Inspection("mlflow", shown, version=self.store.server_version(), runs=runs, files=files, bytes=total, warnings=tuple(warnings),
                          details={"experiments": list(names), "model_versions": len(self.store.versions())})

    def revisions(self, scope: Scope, after: str | None = None) -> Iterator[Revision]:
        return iter(())

    def files(self, revision: str) -> Iterator[FileItem]:
        return iter(())

    def _model_files(self, model: dict[str, Any]) -> Iterator[FileItem]:
        for item in self.store.model_files(model):
            yield replace(item, path=f"{LOGGED}/{model['model_id']}/{item.path}")

    def _described(self, model: dict[str, Any]) -> dict[str, Any]:
        """A logged model beside its files. A metric that is not a number is named, not stored as one."""
        metrics = {name: [[step, value if math.isfinite(value) else str(value), stamp] for step, value, stamp in points]
                   for name, points in model["metrics"].items()}
        return {key: model[key] for key in ("model_id", "name", "status", "params", "tags")} | {"metrics": metrics}

    def _alone(self, model: dict[str, Any], experiment: str) -> RunRecord:
        """A logged model that no listed run made, as a record of its own."""
        extra: dict[str, Any] = {"logged_models": [self._described(model)]}
        if self.store.model_missing(model):
            extra["artifacts_missing"] = True
        return RunRecord(
            model["model_id"], model["name"], experiment, str(model["status"]).lower(),
            timestamp(model["start_time"], unit="ms") if model["start_time"] else "", "", dict(model["params"]),
            dict(model["tags"]), (), tuple(self._model_files(model)), "", "", extra)

    def _record(self, run: dict[str, Any], experiment: str, versions: list[dict[str, Any]],
                models: list[dict[str, Any]] | None = None) -> RunRecord:
        tags = self.store.tags(run)
        series, unplotted = [], {}
        for name, points in self.store.metrics(run).items():
            finite = [MetricPoint(step, value, timestamp(stamp, unit="ms") if stamp else "")
                      for step, value, stamp in points if math.isfinite(value)]
            if len(finite) != len(points):
                unplotted[name] = len(points) - len(finite)
            series.append(MetricSeries(name, tuple(finite)))
        extra: dict[str, Any] = {}
        if unplotted:
            extra["not_finite"] = unplotted
        if versions:
            extra["model_versions"] = versions
        if models:
            extra["logged_models"] = [self._described(model) for model in models]
        if self.store.missing(run) or any(self.store.model_missing(model) for model in models or ()):
            extra["artifacts_missing"] = True
        return RunRecord(
            run["run_id"], run["name"] or tags.get("mlflow.runName", ""), experiment, str(run["status"]).lower(),
            timestamp(run["start_time"], unit="ms") if run["start_time"] else "",
            timestamp(run["end_time"], unit="ms") if run["end_time"] else "", dict(self.store.params(run)), dict(tags),
            tuple(series), (*self.store.artifacts(run), *(i for m in models or () for i in self._model_files(m))),
            tags.get("mlflow.parentRunId", ""),
            tags.get("mlflow.source.git.commit", ""), extra)

    def runs(self, scope: Scope, after: str | None = None) -> Iterator[RunRecord]:
        versions: dict[str, list[dict[str, Any]]] = {}
        for version in self.store.versions():
            versions.setdefault(version.pop("run_id"), []).append(version)
        waiting = after is not None
        for experiment in self.store.experiments():
            if scope.select and experiment["name"] not in scope.select:
                continue
            found = sorted(self.store.runs(experiment["id"]), key=lambda r: (r["start_time"] or 0, r["run_id"]))
            made: dict[str, list[dict[str, Any]]] = {run["run_id"]: [] for run in found}
            alone = []
            for model in self.store.logged(experiment["id"]):
                made[model["run_id"]].append(model) if model["run_id"] in made else alone.append(model)
            for run in found:
                if waiting:
                    waiting = run["run_id"] != after
                    continue
                yield self._record(run, experiment["name"], versions.get(run["run_id"], []), made[run["run_id"]])
            for model in alone:
                if waiting:
                    waiting = model["model_id"] != after
                    continue
                yield self._alone(model, experiment["name"])

    def open(self, item: FileItem, offset: int = 0) -> BinaryIO:
        if item.key.startswith("file:") and isinstance(self.store, _Local) or item.key.startswith("server:") and isinstance(self.store, _Server):
            return self.store.open(item.key, offset)
        raise Unsupported(f"{item.path} does not belong to this source")



