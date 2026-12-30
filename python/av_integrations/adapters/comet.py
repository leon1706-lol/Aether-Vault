"""Comet: `comet://workspace` or `comet://workspace/project` through its REST API v2. Each experiment is one run."""
from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import datetime, timezone
from typing import Any, BinaryIO, ClassVar
from urllib.parse import quote

from av_plugin_sdk.errors import Damaged, NotFound
from av_plugin_sdk.mapping import Field
from av_plugin_sdk.testing import safe_path
from av_plugin_sdk.types import Detection, FileItem, RunRecord, Scope, Warn

from ..core.http import Http, stream_of
from .runsource import RunSource, series_of

_ADDRESS = re.compile(r"(?:comet://|https://www\.comet\.com/)([\w.-]+)(?:/([\w.-]+))?/?")
_MAX = 100_000
_API = "https://www.comet.com"


def _time(millis: Any) -> str:
    if not millis:
        return ""
    return datetime.fromtimestamp(int(millis) / 1000, timezone.utc).isoformat().replace("+00:00", "Z")


def _number(value: Any) -> Any:
    """The service writes numbers as text."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return value


class CometSource(RunSource):
    """Comet: experiments, metrics, parameters, assets and models."""

    PLATFORM = "comet"
    VERSION = "1.0.0"
    LEVEL = 3
    TESTED = "recorded"
    SUMMARY = "Comet: experiments, metrics, parameters, assets and registered models"
    CHECKED_AGAINST = ("https://www.comet.com/docs/v2/api-and-sdk/rest-api/read-endpoints/", "2026-12-28")
    MAPPING: ClassVar[tuple[Field, ...]] = (
        Field("experiment", "run"), Field("metric values", "run.metrics"), Field("parameters", "run.params"),
        Field("tags", "run.tags"), Field("assets", "run.artifacts"), Field("git commit", "run.commit"),
        Field("registered model versions", "run.tags"), Field("other values", "run.extra", "source-metadata"),
        Field("panels, reports and comments", kind="not-mapped"), Field("system metrics of the machine", "run.metrics"),
    )

    workspace = ""
    project = ""
    _http: Any = None

    def detect(self, location: str) -> Detection | None:
        return Detection("comet", location, needs_auth=True) if _ADDRESS.fullmatch(location) else None

    def _open_location(self, location: str) -> str:
        match = _ADDRESS.fullmatch(location)
        if not match:
            raise NotFound(f"{location} is not a Comet address")
        self.workspace, self.project, self._http = match[1], match[2] or "", None
        return location

    def _client(self) -> Any:
        if self._http is None:
            connection = self.context.connection
            secret = connection.secret if connection else ""
            if not secret and self.context.http is None:
                raise NotFound("Comet needs a connection with an API key (`av connection add`)")
            self._http = self.context.http or Http(
                (connection.url if connection else "") or _API, headers={"Authorization": secret},
                allow_private=bool(connection) and connection.options.get("allow_private") == "true")  # type: ignore[union-attr]
        return self._http

    def _get(self, path: str, **params: Any) -> Any:
        return self._client().json(f"api/rest/v2/{path}", params=params)

    def _listed(self, path: str, field: str, **params: Any) -> list[Any]:
        found = self._get(path, **params).get(field) or []
        if len(found) > _MAX:
            raise Damaged(f"more than {_MAX} entries")
        return list(found)

    def _registered(self) -> dict[str, dict[str, str]]:
        """Experiment key -> registered model tags."""
        found: dict[str, dict[str, list[str]]] = {}
        for model in self._listed("registry-model", "registryModels", workspaceName=self.workspace):
            name = str(model["modelName"])
            for version in self._listed("registry-model/details", "versions", workspaceName=self.workspace, modelName=name):
                key = str((version.get("experimentModel") or {}).get("experimentKey") or "")
                found.setdefault(key, {}).setdefault(f"registered_model:{name}", []).append(str(version.get("version")))
        return {key: {tag: ",".join(v) for tag, v in tags.items()} for key, tags in found.items()}

    def _runs(self, scope: Scope) -> Iterator[RunRecord]:
        registered = self._registered()
        projects = self._listed("projects", "projects", workspaceName=self.workspace)
        if self.project:
            projects = [p for p in projects if p.get("projectName") == self.project]
            if not projects:
                raise NotFound(f"the project {self.project} is not in {self.workspace}")
        for project in sorted(projects, key=lambda p: str(p.get("projectName"))):
            listed = self._listed("experiments", "experiments", projectId=str(project["projectId"]), archived="false")
            for entry in sorted(listed, key=lambda e: (e.get("startTimeMillis") or 0, str(e["experimentKey"]))):
                yield self._run(str(project.get("projectName", "")), entry, registered)

    def _run(self, project: str, entry: dict[str, Any], registered: dict[str, dict[str, str]]) -> RunRecord:
        key = str(entry["experimentKey"])
        at = {"experimentKey": key}
        values: dict[str, list[tuple[int, Any, str]]] = {}
        for metric in self._listed("experiment/metrics/summary", "values", **at):
            name = str(metric["name"])
            history = self._listed("experiment/metrics/get-metric", "metrics", metricName=name, **at)
            values[name] = [(p.get("step") if p.get("step") is not None else i, _number(p.get("metricValue")),
                             _time(p.get("timestamp"))) for i, p in enumerate(history)]
        metrics, unplotted = series_of(values)
        params = {str(p["name"]): p.get("valueCurrent") for p in self._listed("experiment/parameters", "values", **at)}
        other = {str(p["name"]): p.get("valueCurrent") for p in self._listed("experiment/log-other", "values", **at)}
        tags = {str(t): "true" for t in self._listed("experiment/tags", "tags", **at)}
        git = self._get("experiment/git/metadata", **at)
        artifacts = self._assets(key)
        ended = entry.get("endTimeMillis")
        return RunRecord(
            key, str(entry.get("experimentName") or ""), project, "finished" if ended else "running",
            _time(entry.get("startTimeMillis")), _time(ended), params, {**tags, **registered.get(key, {})}, metrics,
            artifacts, commit=str(git.get("parent") or ""),
            extra=self._extra(other=other, unplotted=unplotted, git_origin=git.get("origin"), git_branch=git.get("branch")))

    def _assets(self, key: str) -> tuple[FileItem, ...]:
        assets = self._listed("experiment/asset/list", "assets", experimentKey=key, type="all")
        names = [str(a.get("fileName")) for a in assets]
        items = []
        for asset in sorted(assets, key=lambda a: (str(a.get("fileName")), str(a.get("assetId")))):
            name, identifier = str(asset.get("fileName")), str(asset.get("assetId"))
            if names.count(name) > 1:  # one name logged at several steps
                name = f"{identifier}/{name}"
            path = f"{key}/{name}"
            if not safe_path(path):
                self.warnings.append(Warn("unsafe-name", "an asset's name is not usable and is left out", name[:80]))
                continue
            if asset.get("remote"):
                items.append(FileItem(path, int(asset.get("fileSize") or 0), reference=str(asset.get("link") or "")))
                continue
            address = f"api/rest/v2/experiment/asset/get-asset?experimentKey={quote(key)}&assetId={quote(identifier)}"
            items.append(FileItem(path, int(asset.get("fileSize") or 0), key=address))
        return tuple(items)

    def open(self, item: FileItem, offset: int = 0) -> BinaryIO:
        if not item.key:
            raise NotFound(f"{item.path} is only referenced")
        return stream_of(self._client(), item.key, offset)
