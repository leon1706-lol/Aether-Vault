"""Label Studio: `labelstudio://` (all projects) or `labelstudio://<id>` through the API of the connection's server, or
a JSON export file. One project is one revision: its settings, its tasks with labels, and the uploaded files."""
from __future__ import annotations

import hashlib
import io
import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any, BinaryIO, ClassVar
from urllib.parse import parse_qs, unquote, urlsplit

from av_plugin_sdk.base import Source
from av_plugin_sdk.errors import Damaged, NotFound, PluginError
from av_plugin_sdk.mapping import Field
from av_plugin_sdk.testing import safe_path
from av_plugin_sdk.types import Detection, FileItem, Inspection, Revision, Scope, Warn

from ..core.http import Http, stream_of
from ..core.limits import load_json

_ADDRESS = re.compile(r"labelstudio://(\d*)/?")
_UPLOADS = ("/data/upload/", "/data/local-files/")
_EXPORT_LIMIT = 256 * 1024 * 1024
_MAX = 100_000


def _tasks(data: Any) -> list[dict[str, Any]] | None:
    """The list of a JSON export, or None when `data` is something else."""
    if isinstance(data, list) and data and all(isinstance(t, dict) and isinstance(t.get("data"), dict) and
                                               "annotations" in t for t in data):
        return data
    return None


def _labels(tasks: list[dict[str, Any]]) -> dict[str, int]:
    found: dict[str, int] = {}
    for task in tasks:
        for annotation in task.get("annotations") or []:
            for result in annotation.get("result") or []:
                for values in (result.get("value") or {}).values():
                    for value in values if isinstance(values, list) else ():
                        if isinstance(value, str):
                            found[value] = found.get(value, 0) + 1
    return dict(sorted(found.items()))


def _upload(value: str) -> str:
    """The file name to keep an uploaded file under, from its server path."""
    parts = urlsplit(value)
    path = parse_qs(parts.query).get("d", [""])[0] if parts.path == "/data/local-files/" else parts.path
    return unquote(path).removeprefix("/data/upload/").lstrip("/")


class LabelStudioSource(Source):
    """Label Studio projects with tasks, labels and files."""

    VERSION = "1.0.0"
    LEVEL = 2
    TESTED = "server"
    SUMMARY = "Label Studio: projects with tasks, labels, predictions and files"
    CHECKED_AGAINST = ("https://api.labelstud.io/api-reference/introduction/getting-started", "2026-12-28")
    MAPPING: ClassVar[tuple[Field, ...]] = (
        Field("tasks, labels, predictions", "files"), Field("project settings and label config", "files"),
        Field("uploaded files", "files"), Field("project title", "refs"),
        Field("label counts", "imported_from.extra.labels", "source-metadata"),
        Field("files at outside addresses", kind="not-mapped"), Field("users and their rights", kind="not-mapped"),
        Field("history of an annotation", kind="not-mapped"),
    )

    target: str | None = None
    export: Path | None = None
    _http: Any = None
    _built: list[tuple[Revision, list[FileItem]]] | None = None
    warnings: list[Warn]

    def _file(self, location: str) -> list[dict[str, Any]] | None:
        path = Path(location)
        if path.suffix != ".json" or not path.is_file() or path.stat().st_size > _EXPORT_LIMIT:
            return None
        try:
            return _tasks(load_json(path.read_bytes()))
        except Damaged:
            return None

    def detect(self, location: str) -> Detection | None:
        if _ADDRESS.fullmatch(location):
            return Detection("labelstudio", location, needs_auth=True)
        return Detection("labelstudio", str(Path(location).resolve())) if self._file(location) else None

    def _client(self) -> Any:
        if self._http is None:
            connection = self.context.connection
            if self.context.http is None and (connection is None or not connection.url):
                raise NotFound("Label Studio needs a connection with the server's address (`av connection add`)")
            secret = connection.secret if connection else ""
            allow = bool(connection) and connection.options.get("allow_private") == "true"  # type: ignore[union-attr]
            url = connection.url if connection else ""
            headers = {"Authorization": f"Token {secret}"} if secret else {}
            if secret.startswith("eyJ") and secret.count(".") == 2:  # a personal access token is exchanged first
                plain = self.context.http or Http(url, allow_private=allow)
                answer = plain.request("POST", "api/token/refresh", json={"refresh": secret}).json()
                headers = {"Authorization": f"Bearer {answer['access']}"}
            self._http = self.context.http or Http(url, headers=headers, allow_private=allow)
        return self._http

    def _projects(self) -> Iterator[dict[str, Any]]:
        if self.target:
            yield self._client().json(f"api/projects/{int(self.target)}/")
            return
        seen = 0
        for page in range(1, _MAX):
            body = self._client().json("api/projects/", params={"page": page, "page_size": 100})
            for project in body.get("results") or []:
                seen += 1
                yield project
            if not body.get("next") or not body.get("results") or seen >= int(body.get("count", 0)):
                return

    def _size(self, path: str) -> int:
        answer = self._client().request("GET", path, headers={"Range": "bytes=0-0"}, stream=True)
        try:
            total = str(answer.headers.get("Content-Range", "")).rpartition("/")[2]
            return int(total) if total.isdigit() else int(answer.headers.get("Content-Length", -1))
        finally:
            answer.close()

    def _build(self, name: str, project: dict[str, Any] | None, raw: bytes, tasks: list[dict[str, Any]],
               folder: str) -> tuple[Revision, list[FileItem]]:
        files = [FileItem(f"{folder}tasks.json", len(raw), {"sha256": hashlib.sha256(raw).hexdigest()}, key="bytes:")]
        self._contents[files[0].path] = raw
        if project is not None:
            settings = json.dumps(project, indent=1, sort_keys=True).encode()
            files.append(FileItem(f"{folder}project.json", len(settings), key="bytes:"))
            self._contents[files[-1].path] = settings
        outside, seen = 0, set()
        for task in tasks:
            for value in task["data"].values():
                if not isinstance(value, str):
                    continue
                if not value.startswith(_UPLOADS):
                    outside += value.startswith(("http://", "https://", "s3://", "gs://", "azure-blob://"))
                    continue
                upload = _upload(value)
                if value in seen:
                    continue
                seen.add(value)
                if not safe_path(upload):
                    raise Damaged(f"a task names the file {value[:80]!r}, which is not a usable name")
                if self.export is not None:
                    outside += 1
                    continue
                try:
                    files.append(FileItem(f"{folder}files/{upload}", self._size(value), key="url:" + value))
                except NotFound:
                    self.warnings.append(Warn("files-missing", "an uploaded file of a task is not there", value))
        if outside:
            self.warnings.append(Warn("outside-files", f"{outside} files of tasks stay where they are", name))
        stamps = [str(t.get("updated_at", "")) for t in tasks] + [str((project or {}).get("created_at", ""))]
        digest = hashlib.sha256(raw + name.encode()).hexdigest()[:16]
        ref = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-.") or "project"
        revision = Revision(f"{folder or 'export-'}{digest}".replace("/", "-"), time=max(stamps),
                            message=f"Label Studio project {name}", refs=(f"tags/{ref}",),
                            extra={"tasks": len(tasks), "labels": _labels(tasks),
                                   "label_config": str((project or {}).get("label_config", ""))})
        return revision, files

    def _all(self) -> list[tuple[Revision, list[FileItem]]]:
        if self._built is not None:
            return self._built
        self.warnings, self._contents = [], {}
        built = []
        if self.export is not None:
            raw = self.export.read_bytes()
            built.append(self._build(self.export.stem, None, raw, _tasks(load_json(raw)) or [], ""))
        elif self.target is not None:
            for project in self._projects():
                number = int(project["id"])
                raw = self._client().bytes(f"api/projects/{number}/export", _EXPORT_LIMIT,
                                           params={"exportType": "JSON", "download_all_tasks": "true"})
                tasks = load_json(raw)
                built.append(self._build(str(project.get("title") or number), project, raw,
                                         tasks if _tasks(tasks) else [], f"projects/{number}/"))
        else:
            raise NotFound("no Label Studio source was opened")
        self._built = built
        return built

    _contents: dict[str, bytes]

    def _version(self) -> str:
        try:
            return str(self._client().json("api/version").get("release", ""))
        except (PluginError, AttributeError):
            return ""

    def inspect(self, location: str, scope: Scope) -> Inspection:
        match = _ADDRESS.fullmatch(location)
        self._http, self._built = None, None
        if match:
            self.target, self.export = match[1], None
        elif self._file(location):
            self.target, self.export = None, Path(location).resolve()
            location = str(self.export)
        else:
            raise NotFound(f"{location} is not a Label Studio address or JSON export")
        chosen = list(self.revisions(scope))
        files = [item for revision in chosen for item in self.files(revision.id)]
        return Inspection("labelstudio", location, version=self._version() if self.target is not None else "", refs=tuple(ref for r in chosen for ref in r.refs),
                          revisions=len(chosen), files=len(files), bytes=sum(i.size for i in files),
                          warnings=tuple(self.warnings))

    def revisions(self, scope: Scope, after: str | None = None) -> Iterator[Revision]:
        result = [r for r, _ in self._all() if (not scope.since or r.time >= scope.since)
                  and (not scope.select or any(Path(r.refs[0][5:]).match(p) for p in scope.select))]
        if after is not None:
            ids = [r.id for r in result]
            result = result[ids.index(after) + 1:] if after in ids else result
        return iter(result)

    def files(self, revision: str) -> Iterator[FileItem]:
        for found, items in self._all():
            if found.id == revision:
                yield from items
                return
        raise NotFound(f"the project {revision} is not there")

    def open(self, item: FileItem, offset: int = 0) -> BinaryIO:
        if item.key == "bytes:":
            self._all()
            return io.BytesIO(self._contents[item.path][offset:])
        return stream_of(self._client(), item.key[4:], offset)
