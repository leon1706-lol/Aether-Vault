"""A Croissant dataset description (JSON-LD) and the files it names: `https://.../metadata.json` or a local file."""
from __future__ import annotations

import hashlib
import io
import os
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any, BinaryIO, ClassVar
from urllib.parse import unquote, urljoin, urlsplit

from av_plugin_sdk.base import Source
from av_plugin_sdk.errors import Damaged, NotFound, Unsupported
from av_plugin_sdk.mapping import Field
from av_plugin_sdk.testing import safe_path
from av_plugin_sdk.types import Detection, FileItem, Inspection, Revision, Scope, Warn

from ..core.http import Http, stream_of
from ..core.limits import load_json

CHECKED_AGAINST = ("https://docs.mlcommons.org/croissant/docs/croissant-spec.html", "2026-12-28")
_SIZE = re.compile(r"\s*([\d.]+)\s*([KMGT]?)i?B?\s*", re.I)
_SHA256 = re.compile(r"[0-9a-fA-F]{64}")
_UNITS = {"": 1, "K": 10**3, "M": 10**6, "G": 10**9, "T": 10**12}
DESCRIPTION = "croissant.json"


def _is_croissant(document: Any) -> bool:
    if not isinstance(document, dict):
        return False
    marks = str(document.get("conformsTo") or document.get("dct:conformsTo") or "")
    return "mlcommons.org/croissant" in marks


def _type(entry: dict[str, Any]) -> str:
    return str(entry.get("@type", "")).rpartition(":")[2]


class CroissantSource(Source):
    """Croissant dataset descriptions and the files they name."""

    VERSION = "1.0.0"
    LEVEL = 2
    TESTED = "server"
    SUMMARY = "Croissant dataset descriptions and their files"
    MAPPING: ClassVar[tuple[Field, ...]] = (
        Field("files", "files"), Field("file SHA-256", "file.hashes"), Field("description file", "file"),
        Field("name, licence, citation, creator, version", "imported_from.extra"),
        Field("record sets and fields", "kept in the description file", "source-metadata"),
        Field("file sets inside archives", "kept in the description file", "source-metadata"),
    )

    location = ""
    _raw = b""
    _document: dict[str, Any] | None = None
    _http: Any = None

    def _client(self) -> Any:
        if self._http is None:
            connection = self.context.connection
            options = connection.options if connection else {}
            headers = {"Authorization": f"Bearer {connection.secret}"} if connection and connection.secret else {}
            base = self.location if self.location.startswith(("http://", "https://")) else ""
            self._http = self.context.http or Http(base.rsplit("/", 1)[0] if base else "", headers=headers,
                                                   allow_private=options.get("allow_private") == "true")
        return self._http

    def _read(self, location: str) -> bytes:
        if location.startswith(("http://", "https://")):
            self.location = location
            data: bytes = self._client().bytes(location, 16 * 1024 * 1024)
            return data
        path = Path(location)
        if not path.is_file():
            raise NotFound(f"{location} is not there")
        if path.stat().st_size > 16 * 1024 * 1024:
            raise Damaged("the description is too large")
        self.location = str(path.resolve())
        return path.read_bytes()

    def detect(self, location: str) -> Detection | None:
        if location.startswith(("http://", "https://")):
            named = urlsplit(location).path.endswith((".json", ".jsonld"))
            return Detection("croissant", location, confidence="likely") if named else None
        path = Path(location)
        if not (path.is_file() and path.suffix in (".json", ".jsonld") and path.stat().st_size <= 16 * 1024 * 1024):
            return None
        try:
            found = _is_croissant(load_json(path.read_bytes()))
        except Damaged:
            return None
        return Detection("croissant", str(path.resolve())) if found else None

    def inspect(self, location: str, scope: Scope) -> Inspection:
        self._http = None
        self._raw = self._read(location)
        document = load_json(self._raw)
        if not _is_croissant(document):
            raise Unsupported(f"{location} does not say it follows Croissant")
        described = str(document.get("conformsTo") or document.get("dct:conformsTo")).rstrip("/").rpartition("/")[2]
        major, _, minor = described.partition(".")
        if major != "1":
            raise Unsupported(f"this is Croissant {described}; versions 1.x are read")
        self._document = document
        [revision] = self.revisions(scope)
        files = list(self.files(revision.id))
        warnings = [Warn("size-unknown", "the description names no size; it is measured while copying", i.path)
                    for i in files if i.size < 0]
        if minor not in ("0", "1"):
            warnings.append(Warn("newer-format", f"Croissant {described} is newer than 1.1; check the result"))
        if not document.get("license"):
            warnings.append(Warn("no-license", "the description names no licence"))
        return Inspection("croissant", self.location, str(document.get("version", "")), revisions=1, files=len(files),
                          bytes=sum(max(i.size, 0) for i in files), warnings=tuple(warnings))

    def _loaded(self) -> dict[str, Any]:
        if self._document is None:
            raise NotFound("no description was opened")
        return self._document

    def revisions(self, scope: Scope, after: str | None = None) -> Iterator[Revision]:
        document = self._loaded()
        identifier = "croissant-" + hashlib.sha256(self._raw).hexdigest()[:16]
        extra = {key: document[key] for key in ("name", "license", "citeAs", "creator", "version", "url")
                 if document.get(key)}
        if after != identifier:
            yield Revision(identifier, time=str(document.get("dateModified") or document.get("datePublished") or ""),
                           message=str(document.get("name") or "Croissant dataset"), refs=("heads/main",), extra=extra)

    def files(self, revision: str) -> Iterator[FileItem]:
        yield FileItem(DESCRIPTION, len(self._raw), {"sha256": hashlib.sha256(self._raw).hexdigest()}, key="description")
        seen = {DESCRIPTION}
        for entry in self._loaded().get("distribution") or []:
            if not isinstance(entry, dict) or _type(entry) != "FileObject" or entry.get("containedIn"):
                continue  # file sets and parts of archives are described, their bytes are in the archive
            address = str(entry.get("contentUrl", ""))
            name = str(entry.get("name") or entry.get("@id") or "")
            if not safe_path(name):
                name = unquote(urlsplit(address).path.rsplit("/", 1)[-1])
            if not address or not safe_path(name):
                raise Damaged(f"a file of the description has no usable name or address: {address[:80]!r}")
            if name in seen:
                raise Damaged(f"two files of the description are both named {name}")
            seen.add(name)
            stated = _SIZE.fullmatch(str(entry.get("contentSize", "")))
            path, size, key = self._resolve(address)
            if size < 0 and stated and not stated[2]:
                size = int(float(stated[1]))
            digest = str(entry.get("sha256", ""))
            yield FileItem(name, size, {"sha256": digest.lower()} if _SHA256.fullmatch(digest) else {}, key=key or path)

    def _resolve(self, address: str) -> tuple[str, int, str]:
        """`(path or address, size or -1, key)`. A local description reaches only files beside and below it, never the
        rest of this computer."""
        if self.location.startswith(("http://", "https://")):
            full = urljoin(self.location, address)
            if not full.startswith(("http://", "https://")):
                raise Damaged(f"the description names {address[:80]!r}, which is not a web address")
            return full, -1, "url:" + full
        if address.startswith(("http://", "https://")):
            return address, -1, "url:" + address
        top = Path(self.location).parent
        real = Path(os.path.realpath(top / address))
        if urlsplit(address).scheme or Path(os.path.realpath(top)) not in real.parents:
            raise Damaged(f"the description names {address[:80]!r}, which is outside its folder")
        if not real.is_file():
            raise NotFound(f"{address[:80]} is not beside the description")
        return str(real), real.stat().st_size, "file:" + str(real)

    def open(self, item: FileItem, offset: int = 0) -> BinaryIO:
        if item.key == "description":
            return io.BytesIO(self._raw[offset:])
        kind, _, target = item.key.partition(":")
        if kind == "file":
            handle = open(target, "rb")
            handle.seek(offset)
            return handle
        return stream_of(self._client(), target, offset)
