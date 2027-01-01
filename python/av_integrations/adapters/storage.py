"""Buckets and HTTP listings (`s3://`, `az://`, `gs://`, `https://.../`), read through the storage readers AV already
has. Without versions the objects are one revision; with `versions` each change the store kept is one revision."""
from __future__ import annotations

from dataclasses import replace
import datetime as dt
import hashlib
import io
import json
import os
from collections.abc import Callable, Iterator
from typing import Any, BinaryIO, ClassVar, TypeVar

from av_integrations import remotes_io
from av_plugin_sdk.base import Source
from av_plugin_sdk.errors import AuthError, Damaged, NotFound, PluginError, Unsupported
from av_plugin_sdk.mapping import Field
from av_plugin_sdk.types import Detection, FileItem, Inspection, Revision, Scope

T = TypeVar("T")
BLOCK = 8 * 1024 * 1024
SCHEMES = ("s3", "az", "gs", "http", "https")
# the sign-in of a connection, by the variable the reader takes it from
_SECRET = {"s3": "AWS_SECRET_ACCESS_KEY", "az": "AZURE_STORAGE_CONNECTION_STRING", "gs": "GOOGLE_OAUTH_ACCESS_TOKEN",
           "http": "AV_SOURCE_AUTHORIZATION", "https": "AV_SOURCE_AUTHORIZATION"}


def _checked(call: Callable[[], T]) -> T:
    """The reader's errors as the ones every adapter raises."""
    try:
        return call()
    except remotes_io.SourceError as error:
        kind = {"not_found": NotFound, "denied": AuthError, "changed": Damaged, "invalid": Unsupported,
                "private_address": Unsupported}.get(error.reason, PluginError)
        raise kind(str(error)) from error


def _time(seconds: float) -> str:
    return dt.datetime.fromtimestamp(seconds, dt.timezone.utc).isoformat() if seconds else ""


class _Ranged(io.RawIOBase):
    """One object as a file, fetched in ranges."""

    def __init__(self, read: Callable[[int, int], bytes], size: int, offset: int) -> None:
        self._read, self._size, self._at = read, size, offset

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int:
        wanted = min(len(buffer), self._size - self._at, BLOCK)
        if wanted <= 0:
            return 0
        data = _checked(lambda: self._read(self._at, wanted))
        if not data or len(data) > wanted:
            raise Damaged("the store answered with another amount than was asked for")
        buffer[:len(data)] = data
        self._at += len(data)
        return len(data)


class StorageSource(Source):
    """S3, Azure Blob, Google Cloud Storage and HTTP, with object versions."""

    VERSION = "1.0.0"
    LEVEL = 2
    TESTED = "server"
    SUMMARY = "S3, Azure Blob, Google Cloud Storage and HTTP file listings"
    CHECKED_AGAINST = ("https://docs.aws.amazon.com/AmazonS3/latest/API/API_ListObjectVersions.html", "2026-12-29")
    MAPPING: ClassVar[tuple[Field, ...]] = (
        Field("objects", "files"), Field("object version id", "file.key", "source-metadata"),
        Field("change time", "revision.time"), Field("deletions", "revision"),
        Field("ETag, content type, metadata and tags", "revision.extra.objects", "source-metadata"),
        Field("authors and messages", kind="not-mapped"), Field("access rules", kind="not-mapped"),
    )

    store: remotes_io.Source | None = None
    url = ""
    _events: list[remotes_io.Change] | None = None

    def _environment(self, scheme: str) -> dict[str, str]:
        connection = self.context.connection
        env = dict(os.environ)
        if connection:
            env.update({k: v for k, v in connection.options.items() if k in remotes_io.VARIABLES})
            if connection.secret:
                env[_SECRET[scheme]] = connection.secret
        return env

    def detect(self, location: str) -> Detection | None:
        scheme, separator, rest = location.partition("://")
        if not separator or scheme not in SCHEMES or not rest:
            return None
        return Detection("storage", location, confidence="likely" if scheme.startswith("http") else "exact")

    def _connect(self, location: str) -> None:
        if not self.detect(location):
            raise NotFound(f"{location} is not an s3://, az://, gs:// or https:// address")
        options = self.context.connection.options if self.context.connection else {}
        self.url, self._events = location, None
        self.store = _checked(lambda: remotes_io.open_source(
            location, options.get("allow_private") == "true", self._environment(location.partition("://")[0])))

    def _store(self) -> remotes_io.Source:
        if self.store is None:
            raise NotFound("no storage address was opened")
        return self.store

    def _versions(self) -> bool:
        return self.context.setting("versions", False)

    def _objects(self) -> list[remotes_io.Entry]:
        return _checked(lambda: sorted(self._store().entries(), key=lambda e: e.path))

    def _changes(self) -> list[remotes_io.Change]:
        if self._events is None:
            self._events = _checked(lambda: sorted(self._store().history(),
                                                   key=lambda c: (c.mtime, c.path, c.deleted, c.version)))
        return self._events

    def inspect(self, location: str, scope: Scope) -> Inspection:
        self._connect(location)
        objects = self._objects()
        revisions = len(self._changes()) if self._versions() and scope.history else min(1, len(objects))
        return Inspection("storage", location, refs=("heads/main",), revisions=revisions, files=len(objects),
                          bytes=sum(e.size for e in objects))

    def revisions(self, scope: Scope, after: str | None = None) -> Iterator[Revision]:
        found = self._history() if self._versions() and scope.history else self._snapshot()
        if after is not None:
            ids = [r.id for r in found]
            found = found[ids.index(after) + 1:] if after in ids else found
        return iter(found)

    def _snapshot(self) -> list[Revision]:
        objects = self._objects()
        if not objects:
            return []
        digest = hashlib.sha256("".join(f"{e.path}\0{e.size}\0{e.version}\n" for e in objects).encode()).hexdigest()
        described = {e.path: found for e in objects if (found := self._details(e.path))}
        return [Revision(f"snapshot-{digest[:16]}", time=_time(max(e.mtime for e in objects)),
                         message=f"Objects of {self.url}", refs=("heads/main",),
                         extra={"objects": described} if described else {})]

    def _details(self, path: str, version: str = "") -> dict[str, Any]:
        if not self.context.setting("object_details", True):
            return {}
        try:
            return self._store().details(path, version)
        except remotes_io.SourceError as error:
            self.context.log(f"the metadata of an object cannot be read: {error}", item=path, step="read")
            return {}

    def _history(self) -> list[Revision]:
        result: list[Revision] = []
        for number, change in enumerate(self._changes()):
            identifier = f"{number:08d}-" + hashlib.sha256(f"{change.path}\0{change.version}".encode()).hexdigest()[:16]
            found = {} if change.deleted else self._details(change.path, change.version)
            result.append(Revision(identifier, (result[-1].id,) if result else (), time=_time(change.mtime),
                                   message=f"{'Delete' if change.deleted else 'Write'} {change.path}",
                                   extra={"objects": {change.path: found}} if found else {}))
        if result:
            result[-1] = replace(result[-1], refs=("heads/main",))
        return result

    def files(self, revision: str) -> Iterator[FileItem]:
        if revision.startswith("snapshot-"):
            for e in self._objects():
                yield FileItem(e.path, e.size, key=json.dumps(["now", e.path, e.version, e.size]))
            return
        state: dict[str, remotes_io.Change] = {}
        for change in self._changes()[:int(revision.partition("-")[0]) + 1]:
            if change.deleted:
                state.pop(change.path, None)
            else:
                state[change.path] = change
        for path, change in sorted(state.items()):
            yield FileItem(path, change.size, key=json.dumps(["then", path, change.version, change.size]))

    def open(self, item: FileItem, offset: int = 0) -> BinaryIO:
        kind, path, version, size = json.loads(item.key)
        store = self._store()
        read = store.read if kind == "now" else store.read_version
        return io.BufferedReader(_Ranged(lambda start, length: read(path, version, start, length), size, offset), BLOCK)
