"""lakeFS over its HTTP API: `lakefs://repository[/ref[/prefix]]`. Every commit of every branch and tag is one
revision, parents first. The connection's address is the server, its secret `access-key:secret-key`."""
from __future__ import annotations

import base64
import re
from collections.abc import Iterator
from typing import Any, BinaryIO, ClassVar
from urllib.parse import quote

from av_plugin_sdk.base import Source
from av_plugin_sdk.errors import Damaged, NotFound, PluginError
from av_plugin_sdk.mapping import Field, timestamp
from av_plugin_sdk.testing import safe_path
from av_plugin_sdk.types import Detection, FileItem, Identity, Inspection, Revision, Scope, Warn

from ..core.http import Http, stream_of

_ADDRESS = re.compile(r"lakefs://(?P<repo>[a-z0-9][a-z0-9-]{2,62})(?:/(?P<ref>[A-Za-z0-9_][A-Za-z0-9_.-]*)"
                      r"(?:/(?P<prefix>.*))?)?/?")
_MAX = 1_000_000


class LakeFsSource(Source):
    """lakeFS repositories with branches, tags and commits."""

    VERSION = "1.0.0"
    LEVEL = 3
    TESTED = "server"
    SUMMARY = "lakeFS repositories: commits, branches, tags and objects"
    CHECKED_AGAINST = ("https://docs.lakefs.io/reference/api.html", "2026-12-28")
    MAPPING: ClassVar[tuple[Field, ...]] = (
        Field("objects", "files"), Field("object MD5", "file.hashes"), Field("commits and parents", "revision"),
        Field("committer", "revision.author"), Field("commit date", "revision.time"), Field("message", "revision.message"),
        Field("commit metadata", "imported_from.extra"), Field("branches and tags", "refs"),
        Field("object metadata", kind="not-mapped"), Field("hooks, rules and access policies", kind="not-mapped"),
        Field("uncommitted changes", kind="not-mapped"),
    )

    repo = ref = prefix = ""
    _http: Any = None
    _commits: list[tuple[dict[str, Any], list[str]]] | None = None

    def detect(self, location: str) -> Detection | None:
        return Detection("lakefs", location) if _ADDRESS.fullmatch(location) else None

    def _client(self) -> Any:
        if self._http is None:
            connection = self.context.connection
            if self.context.http is None and (connection is None or not connection.url):
                raise NotFound("lakeFS needs a connection with the server's address (`av connection add`)")
            secret = connection.secret if connection else ""
            headers = {"Authorization": "Basic " + base64.b64encode(secret.encode()).decode()} if secret else {}
            self._http = self.context.http or Http(connection.url.rstrip("/") + "/api/v1",  # type: ignore[union-attr]
                                                   headers=headers,
                                                   allow_private=connection.options.get("allow_private") == "true")  # type: ignore[union-attr]
        return self._http

    def _listed(self, path: str, **params: Any) -> Iterator[dict[str, Any]]:
        after, count, seen = "", 0, {""}
        while True:
            page = self._client().json(path, params={**params, "amount": 1000, "after": after})
            for entry in page.get("results") or []:
                count += 1
                if count > _MAX:
                    raise Damaged(f"more than {_MAX} entries")
                yield entry
            paging = page.get("pagination") or {}
            if not paging.get("has_more"):
                return
            after = str(paging.get("next_offset", ""))  # a commit id in a log: no order to compare by
            if after in seen:
                raise Damaged("the server's pages never end")
            seen.add(after)

    def _base(self) -> str:
        if not self.repo:
            raise NotFound("no lakeFS repository was opened")
        return f"repositories/{self.repo}"

    def _refs(self) -> dict[str, list[str]]:
        """commit id -> the AV ref names that point to it."""
        found: dict[str, list[str]] = {}
        for kind, folder in (("branches", "heads"), ("tags", "tags")):
            for entry in self._listed(f"{self._base()}/{kind}"):
                if not self.ref or entry["id"] == self.ref:
                    found.setdefault(str(entry["commit_id"]), []).append(f"{folder}/{entry['id']}")
        if self.ref and not found:
            raise NotFound(f"no branch or tag is named {self.ref}")
        return found

    def _history(self) -> list[tuple[dict[str, Any], list[str]]]:
        """`(commit, refs)`, every parent before its child."""
        if self._commits is None:
            refs = self._refs()
            commits: dict[str, dict[str, Any]] = {}
            for tip in refs:
                if tip in commits:
                    continue
                for commit in self._listed(f"{self._base()}/refs/{quote(tip, safe='')}/commits"):
                    commits.setdefault(str(commit["id"]), commit)
            # the repository's first commit is empty and has no content record
            empty = {key for key, c in commits.items() if not c.get("parents") and not c.get("meta_range_id")}
            waiting = {key: {p for p in c.get("parents") or [] if p in commits and p not in empty}
                       for key, c in commits.items() if key not in empty}
            children: dict[str, list[str]] = {}
            for key, parents in waiting.items():
                for parent in parents:
                    children.setdefault(parent, []).append(key)
            def order(key: str) -> tuple[int, str]:
                return int(commits[key].get("creation_date", 0)), key
            ready = sorted((k for k, p in waiting.items() if not p), key=order, reverse=True)
            result: list[tuple[dict[str, Any], list[str]]] = []
            while ready:
                key = ready.pop()
                commit = {**commits[key], "parents": [p for p in commits[key].get("parents") or [] if p not in empty]}
                result.append((commit, refs.get(key, [])))
                for child in children.get(key, []):
                    waiting[child].discard(key)
                    if not waiting[child]:
                        ready.append(child)
                ready.sort(key=order, reverse=True)
            if len(result) != len(waiting):
                raise Damaged("the commits' parents form a circle")
            self._commits = result
        return self._commits

    def _version(self) -> str:
        try:
            found = self._client().json("api/v1/config")
            return str((found.get("version_config") or {}).get("version", ""))
        except (PluginError, AttributeError):  # an older server, or a sign-in that may not ask
            return ""

    def inspect(self, location: str, scope: Scope) -> Inspection:
        match = _ADDRESS.fullmatch(location)
        if not match:
            raise NotFound(f"{location} is not a lakefs:// address")
        self.repo, self.ref, self.prefix = match["repo"], match["ref"] or "", match["prefix"] or ""
        self._http, self._commits = None, None
        chosen = list(self.revisions(scope))
        tips = [r for r in chosen if r.refs]
        files = {item.path: item for revision in tips for item in self.files(revision.id)}
        warnings = [Warn("prefix", "only objects below the prefix are read", self.prefix)] if self.prefix else []
        return Inspection("lakefs", location, version=self._version(), refs=tuple(sorted(ref for r in chosen for ref in r.refs)),
                          revisions=len(chosen), files=len(files), bytes=sum(i.size for i in files.values()),
                          warnings=tuple(warnings))

    def revisions(self, scope: Scope, after: str | None = None) -> Iterator[Revision]:
        result = []
        for commit, refs in self._history():
            time = timestamp(int(commit.get("creation_date", 0)))
            if scope.since and time < scope.since:
                continue
            who = str(commit.get("committer") or "")
            author = Identity(who) if who else None
            result.append(Revision(str(commit["id"]), parents=tuple(commit["parents"]), author=author, committer=author,
                                   time=time, message=str(commit.get("message", "")), refs=tuple(refs),
                                   extra=dict(commit.get("metadata") or {})))
        if not scope.history:
            result = [r for r in result if r.refs]
        if after is not None:
            ids = [r.id for r in result]
            result = result[ids.index(after) + 1:] if after in ids else result
        return iter(result)

    def files(self, revision: str) -> Iterator[FileItem]:
        path = f"{self._base()}/refs/{quote(revision, safe='')}"
        for entry in self._listed(f"{path}/objects/ls", prefix=self.prefix):
            name = str(entry.get("path", ""))
            if name.endswith("/") and not int(entry.get("size_bytes", 0)):
                continue  # a folder marker
            if not safe_path(name):
                raise Damaged(f"the repository holds an object named {name[:80]!r}, which is not a usable file name")
            checksum = str(entry.get("checksum", "")).strip('"')
            yield FileItem(name, int(entry.get("size_bytes", 0)),
                           {"md5": checksum} if re.fullmatch(r"[0-9a-f]{32}", checksum) else {},
                           key=f"{path}/objects?path={quote(name, safe='')}")

    def open(self, item: FileItem, offset: int = 0) -> BinaryIO:
        return stream_of(self._client(), item.key, offset)
