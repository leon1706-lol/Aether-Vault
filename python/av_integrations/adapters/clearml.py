"""ClearML over the server's REST API: `clearml://` or `clearml://project`. Tasks become runs with their parameters,
scalars, artifacts and models. The connection's address is the API server, its secret `access-key:secret-key`; the files
server is derived from it unless the option `files_url` names it."""
from __future__ import annotations

import base64
import re
from collections.abc import Iterator
from fnmatch import fnmatch
from typing import Any, BinaryIO, ClassVar
from urllib.parse import unquote, urlsplit

from av_plugin_sdk.errors import Damaged, NotFound, PluginError
from av_plugin_sdk.mapping import Field, timestamp
from av_plugin_sdk.testing import safe_path
from av_plugin_sdk.types import Detection, FileItem, RunRecord, Scope

from ..core.http import Http, origin, stream_of
from .cloudml import CloudFiles
from .runsource import RunSource, series_of

_ADDRESS = re.compile(r"clearml://(?P<project>[^?#]*)")
_PAGE, _EVENTS, _MAX = 500, 5000, 2_000_000
_TASK = ["id", "name", "project", "status", "parent", "created", "started", "completed", "hyperparams", "configuration",
         "tags", "system_tags", "execution.artifacts", "comment", "type", "script.version_num", "script.repository",
         "script.branch"]


def files_server(api: str) -> str:
    """Where ClearML keeps files, by its own convention: `api.` becomes `files.`, port 8008 becomes 8081."""
    parts = urlsplit(api)
    host = parts.netloc
    host = "files." + host[4:] if host.startswith("api.") else host.replace(":8008", ":8081")
    return f"{parts.scheme}://{host}"


def _safe(name: str) -> str:
    return re.sub(r"[^\w.=-]+", "_", name).strip(".") or "_"


class ClearMlSource(RunSource):
    """ClearML: projects, tasks with their metrics, and models."""

    VERSION = "1.0.0"
    LEVEL = 3
    TESTED = "server"
    PLATFORM = "clearml"
    SUMMARY = "ClearML: tasks, parameters, scalars, artifacts and models"
    CHECKED_AGAINST = ("https://github.com/clearml/clearml-server/tree/master/apiserver/schema/services", "2026-12-28")
    MAPPING: ClassVar[tuple[Field, ...]] = (
        Field("task id", "run.id", "source-metadata"), Field("name", "run.name"), Field("project", "run.experiment"),
        Field("status", "run.status"), Field("start and end time", "run.started, run.ended"),
        Field("hyperparameters", "run.params"), Field("scalars", "run.metrics"), Field("tags", "run.tags"),
        Field("artifacts and models", "files"), Field("parent task", "run.parent"), Field("git commit", "run.commit"),
        Field("configuration objects", "run.extra.configuration", "source-metadata"),
        Field("console log, plots and debug samples", kind="not-mapped"),
        Field("queues, agents and pipelines", kind="not-mapped"), Field("users and permissions", kind="not-mapped"),
    )

    project = ""
    _http: Any = None
    _token = ""

    def detect(self, location: str) -> Detection | None:
        return Detection("clearml", location, needs_auth=True) if _ADDRESS.fullmatch(location) else None

    def _open_location(self, location: str) -> str:
        match = _ADDRESS.fullmatch(location)
        if not match:
            raise NotFound(f"{location} is not a clearml:// address")
        connection = self.context.connection
        if connection is None or not connection.url or ":" not in connection.secret:
            raise NotFound("ClearML needs a connection with the API server's address and access-key:secret-key")
        self.project, self.cloud = match["project"].strip("/"), CloudFiles()
        private = connection.options.get("allow_private") == "true"
        self._url = connection.url.rstrip("/")
        self._files_url = connection.options.get("files_url") or files_server(self._url)
        signed = "Basic " + base64.b64encode(connection.secret.encode()).decode()
        login = Http(self._url, headers={"Authorization": signed}, allow_private=private)
        with login.request("POST", "auth.login", json={}) as answer:
            self._token = str(self._data("auth.login", answer.json()).get("token", ""))
        if not self._token:
            raise Damaged("the server gave no token")
        self._http = Http(self._url, headers={"Authorization": f"Bearer {self._token}"}, allow_private=private)
        self._private = private
        return location

    @staticmethod
    def _data(name: str, body: Any) -> dict[str, Any]:
        meta = body.get("meta") if isinstance(body, dict) else None
        if not meta or meta.get("result_code") != 200:
            raise PluginError(f"ClearML {name} failed: {str((meta or {}).get('result_msg', ''))[:200]}")
        data: dict[str, Any] = body.get("data") or {}
        return data

    def _call(self, name: str, **body: Any) -> dict[str, Any]:
        with self._http.request("POST", name, json=body) as answer:
            return self._data(name, answer.json())

    def _all(self, name: str, field: str, **body: Any) -> Iterator[dict[str, Any]]:
        seen: set[str] = set()
        for page in range(_MAX // _PAGE):
            found = self._call(name, page=page, page_size=_PAGE, **body).get(field) or []
            for entry in found:
                if entry["id"] in seen:
                    raise Damaged("the server's pages repeat")
                seen.add(entry["id"])
                yield entry
            if len(found) < _PAGE:
                return
        raise Damaged(f"more than {_MAX} entries")

    def _scalars(self, task: str) -> dict[str, list[tuple[int, Any, str]]]:
        values: dict[str, list[tuple[int, Any, str]]] = {}
        scroll, count = "", 0
        while True:
            page = self._call("events.get_task_events", task=task, event_type="training_stats_scalar",
                              batch_size=_EVENTS, **({"scroll_id": scroll} if scroll else {}))
            events = page.get("events") or []
            if not events:
                return values
            count += len(events)
            if count > _MAX:
                raise Damaged(f"more than {_MAX} scalar values")
            for event in events:
                name = f"{event.get('metric', '')}/{event.get('variant', '')}"
                stamp = int(event.get("timestamp") or 0)
                values.setdefault(name, []).append((int(event.get("iter") or 0), event.get("value"),
                                                    timestamp(stamp, unit="ms") if stamp else ""))
            scroll = str(page.get("scroll_id") or "")
            if not scroll:
                return values

    def _web(self, uri: str) -> Http | None:
        """A client for a file, when it lies on the files server; the token goes nowhere else."""
        if "://" not in uri or origin(uri) != origin(self._files_url):
            return None
        return Http(self._files_url, headers={"Authorization": f"Bearer {self._token}"}, allow_private=self._private)

    def _file(self, uri: str, folder: str, size: Any, digest: str) -> Iterator[FileItem]:
        web = self._web(uri)
        if web is None:
            yield from self.cloud.items(uri, folder, self.context, self.warnings)
            return
        name = unquote(urlsplit(uri).path).rsplit("/", 1)[-1]
        path = f"{folder}/{name}"
        if not safe_path(path):
            raise Damaged(f"the server names a file {name[:80]!r}, which is not usable")
        if size is None:
            try:
                with web.request("HEAD", uri) as answer:
                    size = answer.headers.get("Content-Length")
            except NotFound:
                yield from self.cloud.items(uri, folder, self.context, self.warnings)
                return
            if size is None:
                raise Damaged(f"the files server does not say how large {name[:80]} is")
        hashes = {"sha256": digest} if re.fullmatch(r"[0-9a-f]{64}", digest) else {}
        yield FileItem(path, int(size), hashes, key=f"web:{uri}")

    def _runs(self, scope: Scope) -> Iterator[RunRecord]:
        projects = {p["id"]: str(p.get("name", "")) for p in self._all("projects.get_all", "projects", order_by=["id"])}
        wanted = {key for key, name in projects.items()
                  if not self.project or name == self.project or fnmatch(name, self.project + "/*")}
        if self.project and not wanted:
            raise NotFound(f"no project is named {self.project}")
        models: dict[str, list[dict[str, Any]]] = {}
        loose = []
        for model in self._all("models.get_all", "models", order_by=["created"]):
            if model.get("task"):
                models.setdefault(str(model["task"]), []).append(model)
            elif not self.project or model.get("project") in wanted:
                loose.append(model)
        filters: dict[str, Any] = {"project": sorted(wanted)} if self.project else {}
        for task in self._all("tasks.get_all", "tasks", order_by=["created"], only_fields=_TASK, **filters):
            yield self._task(task, projects, models.get(task["id"], []))
        for model in loose:
            yield self._model(model, projects)

    def _model_files(self, model: dict[str, Any]) -> Iterator[FileItem]:
        uri = str(model.get("uri") or "")
        if uri:
            yield from self._file(uri, f"models/{_safe(str(model.get('name', '')))}-{model['id'][:8]}", None, "")

    def _task(self, task: dict[str, Any], projects: dict[str, str], models: list[dict[str, Any]]) -> RunRecord:
        params = {f"{section}/{name}": item.get("value")
                  for section, items in (task.get("hyperparams") or {}).items() for name, item in items.items()}
        files: list[FileItem] = []
        for artifact in (task.get("execution") or {}).get("artifacts") or []:
            if artifact.get("uri"):
                files += self._file(str(artifact["uri"]), f"artifacts/{_safe(str(artifact.get('key', '')))}",
                                    artifact.get("content_size"), str(artifact.get("hash") or ""))
        for model in models:
            files += self._model_files(model)
        metrics, unplotted = series_of(self._scalars(task["id"]))
        script = task.get("script") or {}
        tags = {str(tag): "true" for tag in task.get("tags") or []}
        return RunRecord(
            task["id"], str(task.get("name", "")), projects.get(task.get("project") or "", ""),
            str(task.get("status", "")).lower(), str(task.get("started") or task.get("created") or ""),
            str(task.get("completed") or ""), params, tags, metrics, tuple(files), str(task.get("parent") or ""),
            str(script.get("version_num") or ""),
            self._extra(configuration={k: v.get("value") for k, v in (task.get("configuration") or {}).items()},
                        type=task.get("type"), comment=task.get("comment"), unplotted=unplotted,
                        repository=script.get("repository"), branch=script.get("branch"),
                        system_tags=task.get("system_tags"), models=[m["id"] for m in models]))

    def _model(self, model: dict[str, Any], projects: dict[str, str]) -> RunRecord:
        return RunRecord(
            f"model:{model['id']}", str(model.get("name", "")), projects.get(model.get("project") or "", ""), "ready",
            str(model.get("created") or ""), tags={str(t): "true" for t in model.get("tags") or []},
            artifacts=tuple(self._model_files(model)),
            extra=self._extra(framework=model.get("framework"), comment=model.get("comment"),
                              labels=model.get("labels"), metadata=model.get("metadata")))

    def open(self, item: FileItem, offset: int = 0) -> BinaryIO:
        kind, _, value = item.key.partition(":")
        web = self._web(value) if kind == "web" else None
        if web is None:
            return self.cloud.open(item, offset)
        return stream_of(web, value, offset)

