"""Pachyderm over pachd's HTTP gateway: `pachyderm://[project/]repo[@branch]`. Every commit of the repository is one
revision, parents first; the pipeline that writes the repository comes along as a file. The connection's address is the
gateway, its secret the auth token. Tested with recorded answers."""
from __future__ import annotations

import base64
import binascii
import io
import json
import re
from collections.abc import Iterator
from typing import Any, BinaryIO, ClassVar

from av_plugin_sdk.base import Source
from av_plugin_sdk.errors import Damaged, NotFound, PluginError
from av_plugin_sdk.mapping import Field
from av_plugin_sdk.testing import safe_path
from av_plugin_sdk.types import Detection, FileItem, Inspection, Revision, Scope, Warn

from ..core.http import Http
from ..core.limits import load_json

_ADDRESS = re.compile(r"pachyderm://(?:(?P<project>[\w-]{1,63})/)?(?P<repo>[\w-]{1,63})(?:@(?P<branch>[\w-]{1,63}))?/?")
_MAX, _LINE = 1_000_000, 64 * 1024 * 1024
_PIPELINE = ".pachyderm/pipeline.json"


def _field(found: dict[str, Any], name: str) -> Any:
    """A field by its JSON name, or by the name the .proto file gives it."""
    return found.get(name, found.get(re.sub(r"[A-Z]", lambda m: "_" + m[0].lower(), name)))


class _Chunks(io.RawIOBase):
    """GetFile's answer as a file: one base64 piece per line."""

    def __init__(self, lines: Iterator[Any]) -> None:
        self.lines, self.held = lines, b""

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int:
        while not self.held:
            piece = next(self.lines, None)
            if piece is None:
                return 0
            try:
                self.held = base64.b64decode(piece, validate=True)
            except (binascii.Error, TypeError, ValueError) as error:
                raise Damaged("the server sent a piece that is not base64") from error
        count = min(len(buffer), len(self.held))
        buffer[:count], self.held = self.held[:count], self.held[count:]
        return count


class PachydermSource(Source):
    """Pachyderm repositories, branches, commits and pipelines."""

    VERSION = "1.0.0"
    LEVEL = 3
    TESTED = "recorded"
    SUMMARY = "Pachyderm repositories: commits, branches, files and the pipeline"
    CHECKED_AGAINST = ("https://github.com/pachyderm/pachyderm/blob/master/src/pfs/pfs.proto", "2026-12-28")
    MAPPING: ClassVar[tuple[Field, ...]] = (
        Field("files", "files"), Field("commits and parents", "revision"), Field("start and finish time", "revision.time"),
        Field("description", "revision.message"), Field("provenance", "imported_from.extra"), Field("branches", "refs"),
        Field("pipeline definition", "files"), Field("authors", kind="not-mapped", note="a commit names none"),
        Field("datums, jobs and logs", kind="not-mapped"), Field("access rules", kind="not-mapped"),
    )

    project = repo = branch = ""
    _http: Any = None
    _commits: list[tuple[dict[str, Any], list[str]]] | None = None
    _pipeline: bytes | None = None
    _sizes: dict[str, int] = {}

    def detect(self, location: str) -> Detection | None:
        return Detection("pachyderm", location) if _ADDRESS.fullmatch(location) else None

    def _client(self) -> Any:
        if self._http is None:
            connection = self.context.connection
            if self.context.http is None and (connection is None or not connection.url):
                raise NotFound("Pachyderm needs a connection with the server's address (`av connection add`)")
            secret = connection.secret if connection else ""
            self._http = self.context.http or Http(
                connection.url, headers={"authn-token": secret} if secret else {},  # type: ignore[union-attr]
                allow_private=connection.options.get("allow_private") == "true")  # type: ignore[union-attr]
        return self._http

    def _stream(self, method: str, body: dict[str, Any]) -> Iterator[Any]:
        """The messages of a streaming call: one `{"result": ...}` per line."""
        answer = self._client().request("POST", method, json=body, stream=True)
        with answer:
            count = 0
            for line in answer.iter_lines(chunk_size=65536):
                if not line:
                    continue
                if len(line) > _LINE:
                    raise Damaged("the server sent a line that is too long")
                found = load_json(line)
                if not isinstance(found, dict) or "result" not in found:
                    raise PluginError(f"Pachyderm {method} failed")
                count += 1
                if count > _MAX:
                    raise Damaged(f"more than {_MAX} entries")
                yield found["result"]

    def _repository(self) -> dict[str, Any]:
        if not self.repo:
            raise NotFound("no Pachyderm repository was opened")
        return {"name": self.repo, "type": "user", "project": {"name": self.project}}

    def _refs(self) -> dict[str, list[str]]:
        found: dict[str, list[str]] = {}
        for entry in self._stream("pfs_v2.API/ListBranch", {"repo": self._repository()}):
            name = str(entry.get("branch", {}).get("name", ""))
            if not self.branch or name == self.branch:
                found.setdefault(str((entry.get("head") or {}).get("id", "")), []).append(f"heads/{name}")
        if self.branch and not found:
            raise NotFound(f"no branch is named {self.branch}")
        return found

    def _history(self) -> list[tuple[dict[str, Any], list[str]]]:
        """`(commit, refs)`, every parent before its child. Open commits are left out."""
        if self._commits is None:
            refs = self._refs()
            commits: dict[str, dict[str, Any]] = {}
            for info in self._stream("pfs_v2.API/ListCommit", {"repo": self._repository(), "all": True}):
                if info.get("finished"):
                    commits[str(info["commit"]["id"])] = info
            parents = {key: str((_field(c, "parentCommit") or {}).get("id", "")) for key, c in commits.items()}
            if self.branch:  # only what the branch's head descends from
                wanted: set[str] = set()
                for key in refs:
                    while key in commits and key not in wanted:
                        wanted.add(key)
                        key = parents[key]
                commits = {key: c for key, c in commits.items() if key in wanted}
            result: list[tuple[dict[str, Any], list[str]]] = []
            placed: set[str] = set()
            for key in sorted(commits, key=lambda k: (str(commits[k].get("started", "")), k)):
                chain = []
                while key in commits and key not in placed:
                    if key in chain:
                        raise Damaged("the commits' parents form a circle")
                    chain.append(key)
                    key = parents[key]
                for found in reversed(chain):
                    placed.add(found)
                    parent = parents[found]
                    result.append(({**commits[found], "parent": parent if parent in commits else ""}, refs.get(found, [])))
            self._commits = result
        return self._commits

    def _definition(self, warnings: list[Warn]) -> bytes | None:
        try:
            for info in self._stream("pps_v2.API/ListPipeline", {"details": True}):
                if (info.get("pipeline") or {}).get("name") == self.repo:
                    return json.dumps(info, indent=1, sort_keys=True).encode()
        except PluginError:
            warnings.append(Warn("pipelines", "the pipelines could not be read", self.repo))
        return None

    def inspect(self, location: str, scope: Scope) -> Inspection:
        match = _ADDRESS.fullmatch(location)
        if not match:
            raise NotFound(f"{location} is not a pachyderm:// address")
        self.project, self.repo, self.branch = match["project"] or "default", match["repo"], match["branch"] or ""
        self._http, self._commits, self._sizes = None, None, {}
        warnings: list[Warn] = []
        self._pipeline = self._definition(warnings)
        chosen = list(self.revisions(scope))
        files = {item.path: item for revision in chosen if revision.refs for item in self.files(revision.id)}
        return Inspection("pachyderm", location, refs=tuple(sorted(ref for r in chosen for ref in r.refs)),
                          revisions=len(chosen), files=len(files), bytes=sum(i.size for i in files.values()),
                          warnings=tuple(warnings))

    def revisions(self, scope: Scope, after: str | None = None) -> Iterator[Revision]:
        result = []
        for info, refs in self._history():
            time = str(info["finished"])
            if scope.since and time < scope.since:
                continue
            provenance = [f"{(p.get('repo') or {}).get('name', '')}@{p.get('id', '')}"
                          for p in _field(info, "directProvenance") or []]
            extra = {key: value for key, value in (("provenance", provenance), ("started", info.get("started")),
                                                   ("error", info.get("error"))) if value}
            result.append(Revision(str(info["commit"]["id"]), parents=(info["parent"],) if info["parent"] else (),
                                   time=time, message=str(info.get("description", "")), refs=tuple(refs), extra=extra))
        if not scope.history:
            result = [r for r in result if r.refs]
        if after is not None:
            ids = [r.id for r in result]
            result = result[ids.index(after) + 1:] if after in ids else result
        return iter(result)

    def files(self, revision: str) -> Iterator[FileItem]:
        file = {"commit": {"repo": self._repository(), "id": revision}, "path": "/"}
        found = []
        for entry in self._stream("pfs_v2.API/WalkFile", {"file": file}):
            if _field(entry, "fileType") != "FILE":
                continue
            name = str((entry.get("file") or {}).get("path", "")).lstrip("/")
            if not safe_path(name):
                raise Damaged(f"the repository holds a file named {name[:80]!r}, which is not a usable file name")
            found.append(FileItem(name, int(_field(entry, "sizeBytes") or 0), key=f"file:{revision}\0{name}"))
        if self._pipeline is not None and any(c["commit"]["id"] == revision and refs for c, refs in self._history()):
            found.append(FileItem(_PIPELINE, len(self._pipeline), key="pipeline:"))
        yield from sorted(found, key=lambda item: item.path)

    def open(self, item: FileItem, offset: int = 0) -> BinaryIO:
        kind, _, value = item.key.partition(":")
        if kind == "pipeline" and self._pipeline is not None:
            return io.BytesIO(self._pipeline[offset:])
        if kind != "file":
            raise NotFound(f"{item.path} is not there")
        revision, _, name = value.partition("\0")
        body: dict[str, Any] = {"file": {"commit": {"repo": self._repository(), "id": revision}, "path": "/" + name}}
        if offset:
            body["offset"] = str(offset)
        return io.BufferedReader(_Chunks(self._stream("pfs_v2.API/GetFile", body)))  # type: ignore[arg-type]
