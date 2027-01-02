"""Another tool's data as a folder source (`av fs mount --source hf://...`), over the same adapters `av migrate` uses.

Read only and pinned: the revision an address names is resolved once, when the source is opened. Sign-ins and addresses come
from the environment variables the tool itself uses (`HF_TOKEN`, `LAKECTL_*`, `OLLAMA_MODELS`)."""
from __future__ import annotations

import hashlib
import os
import re
import threading
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import quote

from av_integrations.remotes_io import Entry, Source, SourceError
from av_plugin_sdk import errors
from av_plugin_sdk.context import Connection, Context
from av_plugin_sdk.types import FileItem

SCHEMES = ("hf", "lakefs", "oci", "ollama")
#: files with no SHA-256 up to this size are fetched whole and checked against the hash the source does give
CHECKED_WHOLE = 64 * 1024 * 1024
_REASONS = ((errors.NotFound, "not_found"), (errors.AuthError, "denied"), (errors.Damaged, "changed"),
            (errors.Unsupported, "invalid"), (errors.RateLimited, "unavailable"))


def _refusal(error: Exception) -> SourceError:
    reason = next((name for kind, name in _REASONS if isinstance(error, kind)), "unavailable")
    return SourceError(reason, str(error))


def _digest(kind: str, data: bytes) -> str:
    if kind == "git-blob":
        return hashlib.sha1(b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest()  # git's own id
    return hashlib.new(kind, data).hexdigest()


class AdapterSource(Source):
    writable = False

    def __init__(self, url: str, allow_private: bool = False, env: Mapping[str, str] | None = None) -> None:
        self.url = url
        self._env = {**os.environ, **(env or {})}
        self._private = "true" if allow_private or self._env.get("AV_SOURCE_ALLOW_PRIVATE") == "1" else "false"
        self._lock = threading.Lock()
        self._whole: tuple[str, bytes] = ("", b"")
        try:
            self._adapter, self.revision, strip = getattr(self, f"_{url.partition('://')[0]}")(url)
            self._items: dict[str, FileItem] = {
                item.path.removeprefix(strip): item for item in self._adapter.files(self.revision)}
        except errors.PluginError as error:
            raise _refusal(error) from error
        except OSError as error:
            raise SourceError("unavailable", f"cannot read {url}: {error}") from error

    # -- one method per scheme: (adapter, pinned revision, prefix to leave out of names) ---------------------------------

    def _context(self, kind: str, url: str = "", secret: str = "", **options: str) -> Context:
        return Context(connection=Connection("mount", kind, url, secret, {"allow_private": self._private, **options}))

    def _hf(self, url: str) -> tuple[Any, str, str]:
        from av_integrations.adapters.huggingface import ENDPOINT, HuggingFaceSource, parse

        endpoint = self._env.get("HF_ENDPOINT", ENDPOINT)
        adapter = HuggingFaceSource(self._context("huggingface", endpoint, self._env.get("HF_TOKEN", "")))
        found = parse(url, endpoint)
        if not found:
            raise SourceError("invalid", f"'{url}' needs the form hf://[datasets/|spaces/]owner/name[@revision]")
        adapter.repo = found
        info = adapter._client().json(adapter._api(f"revision/{quote(found[2] or 'main', safe='')}"))
        return adapter, str(info["sha"]), ""

    def _lakefs(self, url: str) -> tuple[Any, str, str]:
        from av_integrations.adapters.lakefs import _ADDRESS, LakeFsSource

        match = _ADDRESS.fullmatch(url)
        server = self._env.get("LAKECTL_SERVER_ENDPOINT_URL", "").rstrip("/").removesuffix("/api/v1")
        if not match or not match["ref"]:
            raise SourceError("invalid", f"'{url}' needs the form lakefs://repository/ref[/prefix]")
        if not server:
            raise SourceError("invalid", "set LAKECTL_SERVER_ENDPOINT_URL to the lakeFS server's address")
        key = self._env.get("LAKECTL_CREDENTIALS_ACCESS_KEY_ID", "")
        secret = f"{key}:{self._env.get('LAKECTL_CREDENTIALS_SECRET_ACCESS_KEY', '')}" if key else ""
        adapter = LakeFsSource(self._context("lakefs", server, secret))
        adapter.repo, adapter.ref = match["repo"], match["ref"]
        adapter.prefix = (match["prefix"] or "").strip("/")
        if adapter.prefix:
            adapter.prefix += "/"
        commit = adapter.ref if re.fullmatch(r"[0-9a-f]{64}", adapter.ref) else next(iter(adapter._refs()))
        return adapter, commit, adapter.prefix

    def _oci(self, url: str) -> tuple[Any, str, str]:
        from av_integrations.adapters.oci import _ADDRESS, OciSource

        match = _ADDRESS.fullmatch(url)
        if not match:
            raise SourceError("invalid", f"'{url}' needs the form oci://host/name[:tag or @digest]")
        user = self._env.get("AV_OCI_USER", "")
        secret = f"{user}:{self._env.get('AV_OCI_PASSWORD', '')}" if user else ""
        adapter = OciSource(self._context("oci", secret=secret,
                                          plain_http="true" if self._env.get("AV_OCI_PLAIN_HTTP") == "1" else "false"))
        adapter.host, adapter.name = match["host"], match["name"]
        adapter.wanted = match["digest"] or match["tag"] or "latest"
        found = adapter._manifests()
        revision, (_, body, _tags) = list(found.items())[-1]  # an index comes after its platforms
        if "manifests" in body:
            names = ", ".join(d for d in found if d != revision)
            raise SourceError("invalid", f"{url} holds several platforms: name one by digest ({names})")
        return adapter, revision, ""

    def _ollama(self, url: str) -> tuple[Any, str, str]:
        from av_integrations.adapters.modelapps import OllamaSource

        name = url.partition("://")[2]
        name = name if ":" in name.rpartition("/")[2] else f"{name}:latest"
        adapter = OllamaSource(Context())
        adapter.root = Path(self._env.get("OLLAMA_MODELS") or Path.home() / ".ollama" / "models").resolve()
        return adapter, name, ""

    # -- the folder -------------------------------------------------------------------------------------------------------

    def _version(self, item: FileItem) -> str:
        for kind in ("sha256", "git-blob", "md5"):
            if kind in item.hashes:
                return f"{kind}:{item.hashes[kind]}"
        return f"{self.revision}:{item.size}"

    def _entry(self, path: str, item: FileItem) -> Entry:
        return Entry(path, item.size, self._version(item), 0.0)

    def entries(self) -> Iterator[Entry]:
        return (self._entry(path, item) for path, item in sorted(self._items.items()))

    def stat(self, path: str) -> Entry | None:
        item = self._items.get(path)
        return None if item is None else self._entry(path, item)

    def content_hash(self, path: str, version: str) -> str | None:
        """The SHA-256 the source declares for this file: the Driver checks the downloaded file against it."""
        kind, _, value = version.partition(":")
        return value if kind == "sha256" else None

    def _fetch(self, item: FileItem, start: int, length: int) -> bytes:
        out = bytearray()
        with self._adapter.open(item, start) as stream:
            while len(out) < length:
                part = stream.read(length - len(out))
                if not part:
                    break
                out += part
        return bytes(out)

    def read(self, path: str, version: str, start: int, length: int) -> bytes:
        item = self._items.get(path)
        if item is None or self._version(item) != version:
            raise SourceError("changed", f"{path} changed in the source")
        if length <= 0:
            return b""
        kind, _, value = version.partition(":")
        try:
            if kind in ("git-blob", "md5") and item.size <= CHECKED_WHOLE:
                with self._lock:
                    if self._whole[0] != path:
                        data = self._fetch(item, 0, item.size)
                        if _digest(kind, data) != value:
                            raise SourceError("changed", f"{path} does not match the hash the source gives for it")
                        self._whole = (path, data)
                    return self._whole[1][start:start + length]
            return self._fetch(item, start, length)
        except errors.PluginError as error:
            raise _refusal(error) from error
        except OSError as error:
            raise SourceError("unavailable", f"cannot read {path}: {error}") from error

    def put(self, path: str, local: Path, expected: str | None) -> str:
        raise SourceError("read_only", "another tool's data can only be read here")

    def delete(self, path: str, expected: str) -> None:
        raise SourceError("read_only", "another tool's data can only be read here")
