"""Apache Iceberg tables from their metadata: one revision per snapshot, with branches and tags, its manifests and the
data and delete files that were live."""
from __future__ import annotations

import io
import re
from collections.abc import Iterator
from typing import Any, BinaryIO, ClassVar

from av_plugin_sdk.base import Source
from av_plugin_sdk.errors import Damaged, NotFound, Unsupported
from av_plugin_sdk.mapping import Field, timestamp
from av_plugin_sdk.types import Detection, FileItem, Inspection, Revision, Scope, Warn

from ..core.limits import load_json
from .tabletree import Tree

_METADATA = re.compile(r"metadata/(?:v(\d+)|(\d+)-[0-9a-f-]+)\.metadata\.json")
_MAX_SNAPSHOTS = 100_000


def _avro(data: bytes, name: str) -> list[dict[str, Any]]:
    try:
        import fastavro
    except ImportError as error:
        raise Unsupported("reading Iceberg manifests needs fastavro "
                          '(`pip install "aether-vault-lite[migrate-tables]"`)') from error
    try:
        return [dict(record) for record in fastavro.reader(io.BytesIO(data))]  # type: ignore[arg-type]
    except Exception as error:  # fastavro raises many types for a broken file
        raise Damaged(f"{name} is not a valid Avro file") from error


#: adopted versions per https://iceberg.apache.org/spec/ (read 2026-12-29); 4 is still being written
_FORMAT_VERSION = 3


class IcebergSource(Source):
    """Apache Iceberg tables with their snapshots."""

    VERSION = "1.0.0"
    LEVEL = 3
    TESTED = "real"
    SUMMARY = "Apache Iceberg tables: every snapshot, with branches and tags"
    CHECKED_AGAINST = ("https://iceberg.apache.org/spec/", "2026-12-28")
    MAPPING: ClassVar[tuple[Field, ...]] = (
        Field("data and delete files", "files"), Field("manifests and table metadata", "files"),
        Field("snapshots and parents", "revision"), Field("branches and tags", "refs"),
        Field("commit time", "revision.time"), Field("operation and summary", "revision.message, imported_from.extra"),
        Field("catalog entries and permissions", kind="not-mapped"),
    )

    tree: Tree | None = None
    metadata: dict[str, Any] | None = None
    current = ""
    _files: dict[str, list[str]]
    warnings: list[Warn]

    @staticmethod
    def _latest(tree: Tree) -> str:
        found = []
        for path in tree.sizes:
            match = _METADATA.fullmatch(path)
            if match:
                found.append((int(match[1] or match[2]), path))
        return max(found)[1] if found else ""

    def detect(self, location: str) -> Detection | None:
        try:
            tree = Tree(location, self.context)
        except NotFound:
            return None
        return Detection("iceberg", tree.location) if self._latest(tree) else None

    def _open_table(self, location: str) -> Tree:
        tree = Tree(location, self.context)
        self.current = self._latest(tree)
        if not self.current:
            raise NotFound(f"{location} is not an Iceberg table (it has no metadata/*.metadata.json)")
        document = load_json(tree.read(self.current))
        if not isinstance(document, dict) or "location" not in document:
            raise Damaged(f"{self.current} is not table metadata")
        self.tree, self.metadata, self._files, self.warnings = tree, document, {}, []
        return tree

    def _inside(self, address: str) -> str | None:
        """The path below the table of an address its metadata names, or None when it lies elsewhere."""
        assert self.metadata is not None
        def bare(text: str) -> str:
            return re.sub(r"^(?:file:(?://)?|s3a://|s3n://)", lambda m: "s3://" if m[0].startswith("s3") else "", text)

        base, found = bare(str(self.metadata["location"])).rstrip("/") + "/", bare(address)
        return found[len(base):] if found.startswith(base) else None

    def _snapshots(self) -> list[dict[str, Any]]:
        if self.metadata is None:
            raise NotFound("no table was opened")
        version = int(self.metadata.get("format-version") or 1)
        if version > _FORMAT_VERSION:
            raise Unsupported(f"this is an Iceberg format version {version} table; versions 1 to {_FORMAT_VERSION} are read",
                              next_step="Update Aether-Vault, or copy the folder as plain files with `--from folder`.")
        found = list(self.metadata.get("snapshots") or [])
        if len(found) > _MAX_SNAPSHOTS:
            raise Damaged(f"more than {_MAX_SNAPSHOTS} snapshots")
        return sorted(found, key=lambda s: (int(s.get("sequence-number", 0)), int(s.get("timestamp-ms", 0))))

    def _snapshot_files(self, snapshot: dict[str, Any]) -> list[str]:
        assert self.tree is not None
        key = str(snapshot["snapshot-id"])
        if key in self._files:
            return self._files[key]
        files, outside, gone = [self.current], 0, 0

        def take(address: str) -> str:
            nonlocal outside, gone
            path = self._inside(address)
            if path is None:
                outside += 1
            elif path not in self.tree.sizes:  # type: ignore[union-attr]
                gone += 1
            else:
                files.append(path)
                return path
            return ""

        listing = take(str(snapshot.get("manifest-list", "")))
        for manifest in _avro(self.tree.read(listing), listing) if listing else []:
            name = take(str(manifest.get("manifest_path", "")))
            for entry in _avro(self.tree.read(name), name) if name else []:
                if entry.get("status") != 2:  # 2: deleted by this manifest
                    take(str((entry.get("data_file") or {}).get("file_path", "")))
        if outside:
            self.warnings.append(Warn("outside-table", f"{outside} files lie outside the table's folder", key))
        if gone:
            self.warnings.append(Warn("files-cleaned", f"{gone} files of this snapshot are gone; it is only partially "
                                      "preserved", key))
        self._files[key] = sorted(set(files))
        return self._files[key]

    def inspect(self, location: str, scope: Scope) -> Inspection:
        tree = self._open_table(location)
        chosen = list(self.revisions(scope))
        files = {path for revision in chosen for path in self._snapshot_files(self._by_id(revision.id))}
        return Inspection("iceberg", tree.location, version=f"format {(self.metadata or {}).get('format-version') or 1}",
                          refs=tuple(sorted(ref for r in chosen for ref in r.refs)),
                          revisions=len(chosen), files=len(files), bytes=sum(tree.sizes[p] for p in files),
                          warnings=tuple(self.warnings))

    def _by_id(self, revision: str) -> dict[str, Any]:
        for snapshot in self._snapshots():
            if str(snapshot["snapshot-id"]) == revision:
                return snapshot
        raise NotFound(f"snapshot {revision} is not there")

    def revisions(self, scope: Scope, after: str | None = None) -> Iterator[Revision]:
        snapshots = self._snapshots()
        assert self.metadata is not None
        refs: dict[str, list[str]] = {}
        for name, ref in (self.metadata.get("refs") or {}).items():
            folder = "tags" if ref.get("type") == "tag" else "heads"
            refs.setdefault(str(ref.get("snapshot-id")), []).append(f"{folder}/{name}")
        known = {str(s["snapshot-id"]) for s in snapshots}
        result = []
        for snapshot in snapshots:
            key, parent = str(snapshot["snapshot-id"]), str(snapshot.get("parent-snapshot-id", ""))
            summary = dict(snapshot.get("summary") or {})
            time = timestamp(int(snapshot["timestamp-ms"]), unit="ms")
            if scope.since and time < scope.since and key not in refs:
                continue
            operation = str(summary.pop("operation", ""))
            extra: dict[str, Any] = {"summary": summary, "schema_id": snapshot.get("schema-id"),
                                     "format_version": self.metadata.get("format-version")}
            result.append(Revision(key, parents=(parent,) if parent in known else (), time=time,
                                   message=f"Snapshot {key}" + (f": {operation}" if operation else ""),
                                   refs=tuple(sorted(refs.get(key, []))), extra=extra))
        if not scope.history:
            result = [r for r in result if r.refs] or result[-1:]
        if after is not None:
            ids = [r.id for r in result]
            result = result[ids.index(after) + 1:] if after in ids else result
        return iter(result)

    def files(self, revision: str) -> Iterator[FileItem]:
        snapshot = self._by_id(revision)
        assert self.tree is not None
        for path in self._snapshot_files(snapshot):
            yield FileItem(path, self.tree.sizes[path], key=path)

    def open(self, item: FileItem, offset: int = 0) -> BinaryIO:
        if self.tree is None:
            raise NotFound("no table was opened")
        return self.tree.open(item.key, offset)
