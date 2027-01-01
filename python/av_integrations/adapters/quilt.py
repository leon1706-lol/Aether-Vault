"""Quilt packages: a folder that holds `.quilt`, or `quilt+s3://bucket[/prefix]`. Each pointer of a package is one
revision: the files its manifest lists. Read directly from the manifests; `quilt3` is not needed."""
from __future__ import annotations

import base64
import hashlib
import io
import json
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, BinaryIO, ClassVar
from urllib.parse import parse_qs, unquote, urlsplit
from urllib.request import url2pathname

from av_integrations import remotes_io
from av_plugin_sdk.base import Source
from av_plugin_sdk.errors import Damaged, NotFound, PluginError
from av_plugin_sdk.mapping import Field
from av_plugin_sdk.testing import safe_path
from av_plugin_sdk.types import Detection, FileItem, Inspection, Revision, Scope, Warn

from .runsource import inside
from .storage import StorageSource
from .tabletree import Tree, _Blocks

_BUCKET = "quilt+s3://"
_CHUNK = 8 * 1024 * 1024
_PARTS = 10_000
_META = 64 * 1024


class _Checked(io.RawIOBase):
    """Verifies Quilt's chunked SHA-256 (the SHA-256 of the SHA-256s of 8 MiB pieces) while the file is read."""

    def __init__(self, stream: BinaryIO, size: int, expected: str, name: str) -> None:
        self.stream, self.expected, self.name = stream, expected, name
        chunk = _CHUNK
        while size > chunk * _PARTS:
            chunk *= 2
        self.chunk, self.left, self.piece = chunk, size, hashlib.sha256()
        self.pieces: list[bytes] = []
        self.filled = 0

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: bytearray | memoryview) -> int:  # type: ignore[override]
        data = self.stream.read(min(len(buffer), self.chunk - self.filled, max(self.left, 1)))
        if data:
            self.piece.update(data)
            self.filled += len(data)
            self.left -= len(data)
            if self.filled == self.chunk:
                self._close_piece()
            buffer[:len(data)] = data
            return len(data)
        if self.filled:
            self._close_piece()
        if self.left or base64.b64encode(hashlib.sha256(b"".join(self.pieces)).digest()).decode() != self.expected:
            raise Damaged(f"{self.name} does not match the hash in its Quilt manifest")
        return 0

    def _close_piece(self) -> None:
        self.pieces.append(self.piece.digest())
        self.piece, self.filled = hashlib.sha256(), 0

    def close(self) -> None:
        self.stream.close()
        super().close()


class QuiltSource(Source):
    """Quilt packages and their revisions."""

    VERSION = "1.0.0"
    LEVEL = 3
    TESTED = "real"
    SUMMARY = "Quilt packages in a folder or an S3 bucket"
    CHECKED_AGAINST = ("https://docs.quilt.bio/quilt-python-sdk/advanced/working-with-manifests", "2026-12-28")
    MAPPING: ClassVar[tuple[Field, ...]] = (
        Field("package revision", "revision"), Field("message", "revision.message"), Field("files", "files"),
        Field("file SHA-256", "file.hashes"), Field("package name", "refs"),
        Field("package and file metadata", "imported_from.extra", "source-metadata"),
        Field("workflow", "imported_from.extra.workflow", "source-metadata"),
        Field("files stored outside the registry", kind="not-mapped"),
    )

    _tree: Tree | None = None
    _data: StorageSource | None = None
    _found: list[tuple[Revision, list[FileItem]]] | None = None
    _bucket = _prefix = ""
    warnings: list[Warn]

    def detect(self, location: str) -> Detection | None:
        if location.startswith(_BUCKET) and location[len(_BUCKET):].strip("/"):
            return Detection("quilt", location)
        root = Path(location)
        return Detection("quilt", str(root.resolve())) if (root / ".quilt" / "named_packages").is_dir() else None

    def _open(self, location: str) -> str:
        found = self.detect(location)
        if not found:
            raise NotFound(f"{location} is neither a folder with `.quilt` nor a quilt+s3:// address")
        self._found, self.warnings = None, []
        if location.startswith(_BUCKET):
            self._bucket, _, prefix = location[len(_BUCKET):].strip("/").partition("/")
            self._prefix = prefix + "/" if prefix else ""
            self._tree = Tree(f"s3://{self._bucket}/{self._prefix}.quilt", self.context)
            self._data = StorageSource(self.context)
            self._data._connect(f"s3://{self._bucket}")
            return location
        self._bucket = self._prefix = ""
        self._data = None
        self._tree = Tree(str(Path(found.location) / ".quilt"), self.context)
        return found.location

    def _item(self, entry: dict[str, Any]) -> FileItem:
        name = str(entry["logical_key"])
        if not safe_path(name):
            raise Damaged(f"a manifest lists {name[:80]!r}, which is not a usable name")
        address = str(entry["physical_keys"][0])
        size = int(entry.get("size") or 0)
        check = entry.get("hash") or {}
        kind, value = str(check.get("type", "")), str(check.get("value", ""))
        hashes = {"sha256": value} if kind == "SHA256" else {}
        parts = urlsplit(address)
        key = ""
        if parts.scheme == "s3" and self._data is not None and parts.netloc == self._bucket:
            version = parse_qs(parts.query).get("versionId", [""])[0]
            key = json.dumps(["s3", unquote(parts.path.lstrip("/")), version, size, kind, value])
        elif parts.scheme == "file" and self._data is None:
            path = Path(url2pathname(parts.path))
            root = Path(self._tree.location).parent  # type: ignore[union-attr]
            found = inside(root, str(path)) if not self.context.setting("follow_files", False) else path
            if found and found.is_file():
                key = json.dumps(["file", str(found), "", size, kind, value])
        if key:
            return FileItem(name, size, hashes, key=key)
        self.warnings.append(Warn("outside-files", "a file is stored elsewhere and only referenced", address[:200]))
        return FileItem(name, size, hashes, reference=address)

    def _manifest(self, top: str) -> tuple[dict[str, Any], list[FileItem], dict[str, Any]]:
        assert self._tree is not None
        lines = self._tree.read(f"packages/{top}").decode("utf-8").splitlines()
        head = json.loads(lines[0])
        files, meta, used = [], {}, 0
        for line in lines[1:]:
            entry = json.loads(line)
            if entry.get("meta"):
                used += len(line)
                if used <= _META:
                    meta[str(entry["logical_key"])] = entry["meta"]
            if entry.get("physical_keys"):
                files.append(self._item(entry))
        return head, files, meta

    def _packages(self) -> Iterator[tuple[str, list[tuple[int, str]]]]:
        assert self._tree is not None
        found: dict[str, list[tuple[int, str]]] = {}
        for path in sorted(self._tree.sizes):
            parts = path.split("/")
            if parts[0] == "named_packages" and len(parts) == 4 and parts[3].isdigit():
                found.setdefault(f"{parts[1]}/{parts[2]}", []).append((int(parts[3]), path))
        for name, pointers in found.items():
            yield name, sorted(pointers)

    def _all(self, scope: Scope) -> list[tuple[Revision, list[FileItem]]]:
        if self._tree is None:
            raise NotFound("no Quilt registry was opened")
        if self._found is None:
            found = []
            self.warnings = []
            try:
                for name, pointers in self._packages():
                    if scope.select and not any(Path(name).match(p) for p in scope.select):
                        continue
                    previous = ""
                    for index, (stamp, pointer) in enumerate(pointers):
                        top = self._tree.read(pointer).decode("ascii").strip()
                        identifier = f"{name}@{top[:16]}"
                        if previous == identifier:
                            continue
                        head, files, meta = self._manifest(top)
                        extra = {key: value for key, value in (("top_hash", top), ("user_meta", head.get("user_meta")),
                                                               ("workflow", head.get("workflow")), ("meta", meta)) if value}
                        last = index == len(pointers) - 1
                        revision = Revision(
                            identifier, (previous,) if previous else (),
                            time=datetime.fromtimestamp(stamp, timezone.utc).isoformat().replace("+00:00", "Z"),
                            message=str(head.get("message") or f"Quilt package {name}"),
                            refs=(f"heads/{name}",) if last else (f"tags/{name}/{stamp}",), extra=extra)
                        previous = identifier
                        found.append((revision, files))
            except (ValueError, KeyError, IndexError, TypeError) as error:
                raise Damaged(f"a Quilt manifest or pointer cannot be read: {error}") from error
            self._found = found
        return self._found

    def inspect(self, location: str, scope: Scope) -> Inspection:
        shown = self._open(location)
        chosen = list(self.revisions(scope))
        files = [item for revision in chosen for item in self.files(revision.id)]
        return Inspection("quilt", shown, refs=tuple(ref for r in chosen for ref in r.refs), revisions=len(chosen),
                          files=len(files), bytes=sum(i.size for i in files if i.key), warnings=tuple(self.warnings))

    def revisions(self, scope: Scope, after: str | None = None) -> Iterator[Revision]:
        result = [r for r, _ in self._all(scope) if not scope.since or r.time >= scope.since]
        if not scope.history:
            result = [r for r in result if r.refs[0].startswith("heads/")]
        if after is not None:
            ids = [r.id for r in result]
            result = result[ids.index(after) + 1:] if after in ids else result
        return iter(result)

    def files(self, revision: str) -> Iterator[FileItem]:
        for found, items in self._all(Scope()):
            if found.id == revision:
                yield from items
                return
        raise NotFound(f"the package revision {revision} is not there")

    def open(self, item: FileItem, offset: int = 0) -> BinaryIO:
        if not item.key:
            raise NotFound(f"{item.path} is only referenced")
        where, path, version, size, kind, value = json.loads(item.key)
        stream: BinaryIO
        if where == "file":
            stream = open(path, "rb")
        else:
            assert self._data is not None
            stream = io.BufferedReader(_Blocks(self._blocks(path, version, size, offset)))
        if kind == "sha2-256-chunked":  # the whole file is hashed, so a resumed read starts at the beginning
            if where != "file":
                stream = io.BufferedReader(_Blocks(self._blocks(path, version, size, 0)))
            stream = io.BufferedReader(_Checked(stream, size, value, item.path))
            while offset:
                skipped = stream.read(min(offset, 1 << 20))
                if not skipped:
                    break
                offset -= len(skipped)
        elif where == "file":
            stream.seek(offset)
        return stream

    def _blocks(self, path: str, version: str, size: int, offset: int) -> Iterator[bytes]:
        store = self._data._store()  # type: ignore[union-attr]
        at = offset
        while at < size:
            try:
                length = min(1 << 22, size - at)
                block = store.read_version(path, version, at, length) if version else store.read(path, "", at, length)
            except remotes_io.SourceError as error:
                raise PluginError(str(error)) from error
            if not block:
                raise Damaged(f"{path} ended early")
            at += len(block)
            yield block
