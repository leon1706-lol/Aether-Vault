"""OCI registries (images, ORAS and model artifacts) over the Distribution API: `oci://host[:port]/name[:tag|@digest]`.
Every manifest is one revision; its layers, its configuration and the manifest itself are the files."""
from __future__ import annotations

import base64
import hashlib
import io
import re
from collections.abc import Iterator
from typing import Any, BinaryIO, ClassVar
from urllib.parse import quote, urlsplit

from av_plugin_sdk.base import Source
from av_plugin_sdk.errors import AuthError, Damaged, NotFound
from av_plugin_sdk.mapping import Field
from av_plugin_sdk.testing import safe_path
from av_plugin_sdk.types import Detection, FileItem, Inspection, Revision, Scope, Warn

from ..core.http import Http, stream_of
from ..core.limits import load_json

CHECKED_AGAINST = ("https://github.com/opencontainers/distribution-spec/blob/main/spec.md", "2026-12-28")
_ADDRESS = re.compile(r"oci://(?P<host>[A-Za-z0-9.-]+(?::\d+)?)/(?P<name>[a-z0-9]+(?:(?:[._]|__|-+|/)[a-z0-9]+)*)"
                      r"(?::(?P<tag>[A-Za-z0-9_][A-Za-z0-9._-]{0,127})|@(?P<digest>sha256:[0-9a-f]{64}))?")
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
_TYPES = ("application/vnd.oci.image.index.v1+json", "application/vnd.docker.distribution.manifest.list.v2+json",
          "application/vnd.oci.image.manifest.v1+json", "application/vnd.docker.distribution.manifest.v2+json",
          "application/vnd.oci.artifact.manifest.v1+json")
_TITLE, _CREATED = "org.opencontainers.image.title", "org.opencontainers.image.created"
MAX_MANIFEST = 4 * 1024 * 1024
MAX_MANIFESTS = 10_000


class OciSource(Source):
    """OCI registries: images, ORAS and model artifacts."""

    VERSION = "1.0.0"
    LEVEL = 2
    TESTED = "server"
    SUMMARY = "OCI registries: images, ORAS and model artifacts"
    MAPPING: ClassVar[tuple[Field, ...]] = (
        Field("layers and configuration", "files"), Field("manifest", "file"), Field("digests", "file.hashes"),
        Field("tags", "refs"), Field("annotations", "imported_from.extra", "source-metadata"),
        Field("created annotation", "revision.time"), Field("media types", "imported_from.extra", "source-metadata"),
        Field("signatures and referrers", kind="not-mapped"), Field("history between tags", kind="not-mapped"),
    )

    host = name = wanted = ""
    _http: Any = None
    _found: dict[str, tuple[bytes, dict[str, Any], list[str]]] | None = None

    def _options(self) -> tuple[dict[str, str], str]:
        connection = self.context.connection
        return (dict(connection.options), connection.secret) if connection else ({}, "")

    def _client(self) -> Any:
        if self._http is None:
            options, _ = self._options()
            scheme = "http" if options.get("plain_http") == "true" else "https"
            self._http = self.context.http or Http(f"{scheme}://{self.host}",
                                                   allow_private=options.get("allow_private") == "true",
                                                   challenge=self._token)
        return self._http

    def _token(self, asked: str) -> str | None:
        """The registry's token sign-in: `Bearer realm=...,service=...,scope=...`, or plain Basic."""
        options, secret = self._options()
        basic = "Basic " + base64.b64encode(secret.encode()).decode() if ":" in secret else ""
        if asked.lower().startswith("basic"):
            return basic or None
        values = dict(re.findall(r'(\w+)="([^"]*)"', asked))
        realm = values.get("realm", "")
        if not asked.lower().startswith("bearer") or not realm:
            return None
        parts = urlsplit(realm)
        own = parts.netloc == self.host or parts.scheme == "https"
        client = Http(f"{parts.scheme}://{parts.netloc}", headers={"Authorization": basic} if basic and own else {},
                      allow_private=options.get("allow_private") == "true")
        answer = client.json(parts.path, params={k: v for k, v in values.items() if k in ("service", "scope")})
        token = answer.get("token") or answer.get("access_token")
        if not token:
            raise AuthError(f"{parts.netloc} gave no token")
        self.context.hide(str(token))
        return f"Bearer {token}"

    def detect(self, location: str) -> Detection | None:
        return Detection("oci", location) if _ADDRESS.fullmatch(location) else None

    def inspect(self, location: str, scope: Scope) -> Inspection:
        match = _ADDRESS.fullmatch(location)
        if not match:
            raise NotFound(f"{location} is not an oci://host/name address")
        self.host, self.name = match["host"], match["name"]
        self.wanted = match["digest"] or match["tag"] or ""
        self._http, self._found = None, None
        found = self._manifests()
        files = {item.key: item for digest in found for item in self.files(digest)}
        warnings = tuple(Warn("index", "a multi-platform index: each platform is its own revision", digest)
                         for digest, (_, body, _) in found.items() if "manifests" in body)
        return Inspection("oci", location, refs=tuple(f"tags/{t}" for _, _, tags in found.values() for t in tags),
                          revisions=len(found), files=len(files), bytes=sum(i.size for i in files.values()),
                          warnings=warnings)

    def _tags(self) -> list[str]:
        tags: list[str] = []
        for page in self._client().pages(f"v2/{self.name}/tags/list"):
            tags += [str(t) for t in page.get("tags") or []]
        return sorted(set(tags))

    def _manifest(self, reference: str) -> tuple[str, bytes, dict[str, Any]]:
        data = self._client().bytes(f"v2/{self.name}/manifests/{quote(reference, safe=':')}", MAX_MANIFEST,
                                    headers={"Accept": ", ".join(_TYPES)})
        digest = "sha256:" + hashlib.sha256(data).hexdigest()
        if _DIGEST.fullmatch(reference) and digest != reference:
            raise Damaged(f"the manifest {reference[:19]} does not match its digest")
        body = load_json(data)
        if not isinstance(body, dict):
            raise Damaged("a manifest is not a JSON object")
        return digest, data, body

    def _manifests(self) -> dict[str, tuple[bytes, dict[str, Any], list[str]]]:
        """Digest -> (bytes, parsed, tags), the platforms of an index before the index itself."""
        if self._found is None:
            found: dict[str, tuple[bytes, dict[str, Any], list[str]]] = {}

            def take(reference: str, depth: int = 0) -> str:
                if reference in found:
                    return reference
                if len(found) >= MAX_MANIFESTS or depth > 3:
                    raise Damaged("too many manifests, or indexes nested too deeply")
                digest, data, body = self._manifest(reference)
                for child in body.get("manifests") or []:
                    name = str(child.get("digest", ""))
                    if not _DIGEST.fullmatch(name):
                        raise Damaged("an index names something that is not a digest")
                    take(name, depth + 1)
                found.setdefault(digest, (data, body, []))
                return digest

            if _DIGEST.fullmatch(self.wanted):
                take(self.wanted)
            else:
                for tag in [self.wanted] if self.wanted else self._tags():
                    digest = take(tag)
                    found[digest][2].append(tag)
            self._found = found
        return self._found

    def revisions(self, scope: Scope, after: str | None = None) -> Iterator[Revision]:
        result = []
        for digest, (_, body, tags) in self._manifests().items():
            annotations = body.get("annotations") or {}
            time = str(annotations.get(_CREATED, ""))
            if scope.since and time and time < scope.since:
                continue
            extra: dict[str, Any] = {"mediaType": body.get("mediaType", "")}
            if annotations:
                extra["annotations"] = annotations
            result.append(Revision(digest, time=time, message=f"{self.name} {', '.join(tags) or digest[:19]}",
                                   refs=tuple(f"tags/{t}" for t in tags), extra=extra))
        if after is not None:
            ids = [r.id for r in result]
            result = result[ids.index(after) + 1:] if after in ids else result
        return iter(result)

    def files(self, revision: str) -> Iterator[FileItem]:
        data, body, _ = self._manifests()[revision]
        yield FileItem("manifest.json", len(data), {"sha256": revision[7:]}, key=f"manifest:{revision}")
        described = [("config.json", body["config"])] if body.get("config") else []
        described += [("", layer) for layer in (body.get("layers") or body.get("blobs") or [])]
        used = {"manifest.json"}
        for name, entry in described:
            digest = str(entry.get("digest", ""))
            if not _DIGEST.fullmatch(digest):
                raise Damaged("a manifest names something that is not a digest")
            title = str((entry.get("annotations") or {}).get(_TITLE, ""))
            path = name or (title if safe_path(title) else f"layers/{digest[7:]}")
            if path in used:
                path = f"layers/{digest[7:]}" if f"layers/{digest[7:]}" not in used else ""
            if path:
                used.add(path)
                yield FileItem(path, int(entry.get("size", 0)), {"sha256": digest[7:]}, key=digest)

    def open(self, item: FileItem, offset: int = 0) -> BinaryIO:
        if item.key.startswith("manifest:"):
            data = self._manifests()[item.key[len("manifest:"):]][0]
            return io.BytesIO(data[offset:])
        return stream_of(self._client(), f"v2/{self.name}/blobs/{item.key}", offset)
