"""Hugging Face Hub: models, datasets and Spaces with every branch, tag and commit, read over its HTTP API; or a local
Hub cache folder. Addresses: `hf://[datasets/|spaces/]owner/name[@revision]` or the page's https address."""
from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any, BinaryIO, ClassVar
from urllib.parse import quote, urlsplit

from av_plugin_sdk.base import Source
from av_plugin_sdk.errors import Damaged, NotFound
from av_plugin_sdk.mapping import Field
from av_plugin_sdk.testing import safe_path
from av_plugin_sdk.types import Detection, FileItem, Identity, Inspection, Revision, Scope, Warn

from ..core.http import Http, stream_of
from ..rules.history import order_revisions

ENDPOINT = "https://huggingface.co"
CHECKED_AGAINST = ("https://huggingface.co/docs/hub/api", "2026-12-28")
KINDS = ("models", "datasets", "spaces")


def parse(location: str, endpoint: str = ENDPOINT) -> tuple[str, str, str] | None:
    """`(kind, owner/name, revision)` of an address, else None."""
    if location.startswith("hf://"):
        path = location[len("hf://"):]
    elif location.startswith(endpoint.rstrip("/") + "/"):
        path = urlsplit(location).path
    else:
        return None
    path, _, revision = path.strip("/").partition("@")
    parts = path.split("/")
    kind = parts.pop(0) if len(parts) > 1 and parts[0] in KINDS else "models"
    if len(parts) > 2 and parts[2] == "tree" and len(parts) > 3:
        revision, parts = revision or "/".join(parts[3:]), parts[:2]
    if len(parts) not in (1, 2) or not all(safe_path(p) for p in parts):
        return None
    return kind, "/".join(parts), revision


def _cache_folder(location: str) -> Path | None:
    root = Path(location)
    return root if root.name.partition("--")[0] in KINDS and (root / "snapshots").is_dir() else None


class HuggingFaceSource(Source):
    """Hugging Face models, datasets and Spaces, with their revisions."""

    VERSION = "1.0.0"
    LEVEL = 3
    TESTED = "live"
    SUMMARY = "Hugging Face Hub models, datasets and Spaces, or its local cache"
    MAPPING: ClassVar[tuple[Field, ...]] = (
        Field("commit", "revision"), Field("commit title and message", "revision.message"),
        Field("authors", "revision.author", "lossy", "the Hub names accounts, without e-mail addresses"),
        Field("commit date", "revision.time"), Field("branches and tags", "refs"), Field("files", "files"),
        Field("large-file SHA-256", "file.hashes"), Field("model card", "file"),
        Field("licence and gating", "imported_from.extra", "source-metadata"),
        Field("discussions and pull requests", kind="not-mapped"), Field("downloads and likes", kind="not-mapped"),
        Field("commit parents", "revision.parents", "lossy", "rebuilt from each branch's own order"),
    )

    repo: tuple[str, str, str] | None = None
    cache: Path | None = None
    _http: Any = None
    _commits: tuple[list[str], dict[str, Revision]] | None = None

    def _options(self) -> tuple[str, dict[str, str], str]:
        connection = self.context.connection
        if not connection:
            return ENDPOINT, {}, ""
        return (connection.url or ENDPOINT).rstrip("/"), dict(connection.options), connection.secret

    def _client(self) -> Any:
        if self._http is None:
            endpoint, options, secret = self._options()
            self._http = self.context.http or Http(endpoint, headers={"Authorization": f"Bearer {secret}"} if secret else {},
                                                   allow_private=options.get("allow_private") == "true")
        return self._http

    def _api(self, tail: str) -> str:
        assert self.repo
        return f"api/{self.repo[0]}/{quote(self.repo[1])}/{tail}"

    def detect(self, location: str) -> Detection | None:
        if _cache_folder(location):
            return Detection("huggingface", str(Path(location).resolve()))
        found = parse(location, self._options()[0])
        return Detection("huggingface", location) if found else None

    def inspect(self, location: str, scope: Scope) -> Inspection:
        self._commits = None
        self.cache = _cache_folder(location)
        warnings: list[Warn] = []
        details: dict[str, Any] = {}
        if self.cache:
            shown = str(self.cache.resolve())
        else:
            self.repo = parse(location, self._options()[0])
            if not self.repo:
                raise NotFound(f"{location} is not a Hugging Face address or cache folder")
            shown = f"hf://{self.repo[0]}/{self.repo[1]}"
            info = self._client().json(self._api(f"revision/{quote(self.repo[2] or 'main', safe='')}"))
            licence = (info.get("cardData") or {}).get("license")
            details = {"private": bool(info.get("private")), "gated": bool(info.get("gated")), "license": licence or ""}
            if info.get("gated"):
                warnings.append(Warn("gated", "the owner of this repository set terms for its use"))
            if not licence:
                warnings.append(Warn("no-license", "the repository names no licence"))
        order, commits = self._history(scope)
        head = list(self.files(order[-1])) if order else []
        return Inspection("huggingface", shown, refs=tuple(ref for r in commits.values() for ref in r.refs),
                          revisions=len(order), files=len(head), bytes=sum(item.size for item in head),
                          warnings=tuple(warnings), details=details)

    def _history(self, scope: Scope) -> tuple[list[str], dict[str, Revision]]:
        """Every revision in import order."""
        if self._commits is None:
            commits = self._cached() if self.cache else self._listed()
            order, why = order_revisions([(r.id, r.parents) for r in commits.values()])
            if why:
                raise Damaged(f"the history of this repository is not consistent ({why})")
            self._commits = order, commits
        order, commits = self._commits
        if not scope.history:
            order = order[-1:]
        if scope.since:
            order = [i for i in order if commits[i].time >= scope.since]
        return order, commits

    def _cached(self) -> dict[str, Revision]:
        assert self.cache
        refs: dict[str, list[str]] = {}
        for path in sorted((self.cache / "refs").rglob("*")) if (self.cache / "refs").is_dir() else []:
            if path.is_file():
                name = path.relative_to(self.cache / "refs").as_posix()
                refs.setdefault(path.read_text(encoding="utf-8").strip(), []).append(f"heads/{name}")
        return {folder.name: Revision(folder.name, message="Snapshot from the Hugging Face cache",
                                      refs=tuple(refs.get(folder.name, ())))
                for folder in sorted((self.cache / "snapshots").iterdir()) if folder.is_dir()}

    def _listed(self) -> dict[str, Revision]:
        assert self.repo
        client, wanted = self._client(), self.repo[2]
        refs = client.json(self._api("refs"))
        named = [(f"heads/{b['name']}", b["name"]) for b in refs.get("branches") or []]
        named += [(f"tags/{t['name']}", t["name"]) for t in refs.get("tags") or []]
        if wanted:
            named = [n for n in named if n[1] == wanted] or [("", wanted)]
        found: dict[str, dict[str, Any]] = {}
        parents: dict[str, str] = {}
        labels: dict[str, list[str]] = {}
        for ref, name in named:
            history: list[dict[str, Any]] = []
            for page in client.pages(self._api(f"commits/{quote(name, safe='')}")):
                history += page
            for position, commit in enumerate(history):  # newest first
                found.setdefault(commit["id"], commit)
                if position + 1 < len(history):
                    parents.setdefault(commit["id"], history[position + 1]["id"])
            if history and ref:
                labels.setdefault(history[0]["id"], []).append(ref)
        result = {}
        for identifier, commit in sorted(found.items(), key=lambda kv: (str(kv[1].get("date", "")), kv[0])):
            authors = [str(a.get("user", "")) for a in commit.get("authors") or []]
            message = "\n\n".join(p for p in (str(commit.get("title", "")), str(commit.get("message", "")).strip()) if p)
            result[identifier] = Revision(
                identifier, (parents[identifier],) if identifier in parents else (),
                Identity(authors[0]) if authors else None, time=str(commit.get("date", "")), message=message,
                refs=tuple(labels.get(identifier, ())), extra={"authors": authors} if len(authors) > 1 else {})
        return result

    def revisions(self, scope: Scope, after: str | None = None) -> Iterator[Revision]:
        order, commits = self._history(scope)
        if after is not None:
            order = order[order.index(after) + 1:] if after in order else order
        return iter([commits[i] for i in order])

    def files(self, revision: str) -> Iterator[FileItem]:
        if self.cache:
            yield from self._cached_files(revision)
            return
        for page in self._client().pages(self._api(f"tree/{quote(revision, safe='')}"), params={"recursive": "true"}):
            for entry in page:
                if entry.get("type") != "file":
                    continue
                path = str(entry.get("path", ""))
                if not safe_path(path):
                    raise Damaged(f"the repository lists the path {path!r}, which leads out of it")
                large = entry.get("lfs")
                hashes = {"sha256": large["oid"]} if large else {"git-blob": entry["oid"]}
                yield FileItem(path, int(large["size"] if large else entry["size"]), hashes, key=f"{revision}/{path}")

    def _snapshot_file(self, revision: str, path: str) -> Path | None:
        """A file of a snapshot, followed to its blob only inside this repository's cache folder."""
        assert self.cache
        real = Path(os.path.realpath(self.cache / "snapshots" / revision / path))
        return real if Path(os.path.realpath(self.cache)) in real.parents and real.is_file() else None

    def _cached_files(self, revision: str) -> Iterator[FileItem]:
        assert self.cache
        folder = self.cache / "snapshots" / revision
        for path in sorted(folder.rglob("*")):
            relative = path.relative_to(folder).as_posix()
            real = None if path.is_dir() else self._snapshot_file(revision, relative)
            if real:
                blob = real.name
                hashes = {"sha256": blob} if real.parent.name == "blobs" and len(blob) == 64 else {}
                yield FileItem(relative, real.stat().st_size, hashes, key=f"{revision}/{relative}")

    def open(self, item: FileItem, offset: int = 0) -> BinaryIO:
        revision, _, path = item.key.partition("/")
        if self.cache:
            real = self._snapshot_file(revision, path)
            if not real:
                raise NotFound(f"{item.path} is not in the cache")
            handle = open(real, "rb")
            handle.seek(offset)
            return handle
        assert self.repo
        prefix = "" if self.repo[0] == "models" else f"{self.repo[0]}/"
        url = f"{prefix}{quote(self.repo[1])}/resolve/{quote(revision, safe='')}/{quote(path)}"
        return stream_of(self._client(), url, offset)
