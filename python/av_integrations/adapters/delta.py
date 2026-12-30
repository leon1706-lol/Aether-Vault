"""Delta Lake tables from their transaction log: one revision per table version, holding the data files that were live
then and the log up to it, so that the table opens again from an export. No Spark."""
from __future__ import annotations

import io
import re
from collections.abc import Iterator
from typing import Any, BinaryIO, ClassVar
from urllib.parse import unquote

from av_plugin_sdk.base import Source
from av_plugin_sdk.errors import Damaged, NotFound, Unsupported
from av_plugin_sdk.mapping import Field, timestamp
from av_plugin_sdk.testing import safe_path
from av_plugin_sdk.types import Detection, FileItem, Inspection, Revision, Scope, Warn

from ..core.limits import load_json
from .tabletree import Tree

_LOG = "_delta_log/"
_COMMIT = re.compile(r"(\d{20})\.json")
_CHECKPOINT = re.compile(r"(\d{20})\.checkpoint(?:\.(\d{10})\.(\d{10}))?\.parquet")
_Z85 = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ.-:+=^!/*?&<>()[]{}@%$#"


def z85_uuid(text: str) -> str:
    """The UUID written as 20 base85 characters."""
    value = 0
    for at in range(0, len(text), 5):
        word = 0
        for char in text[at:at + 5]:
            digit = _Z85.find(char)
            if digit < 0:
                raise Damaged("a deletion vector names no valid file")
            word = word * 85 + digit
        if word >= 2**32:
            raise Damaged("a deletion vector names no valid file")
        value = (value << 32) | word
    digits = f"{value:032x}"
    return "-".join((digits[:8], digits[8:12], digits[12:16], digits[16:20], digits[20:]))


def _vector(add: dict[str, Any]) -> str:
    """The file of an add action's deletion vector, or ""."""
    vector = add.get("deletionVector") or {}
    kind, value = vector.get("storageType"), str(vector.get("pathOrInlineDv", ""))
    if kind == "u":
        if len(value) < 20:
            raise Damaged("a deletion vector names no valid file")
        prefix = value[:-20]
        return f"{prefix + '/' if prefix else ''}deletion_vector_{z85_uuid(value[-20:])}.bin"
    if kind == "p":
        return value
    return ""


#: as https://github.com/delta-io/delta/blob/master/PROTOCOL.md lists them (read 2026-12-29)
_READER_VERSION = 3
_READER_FEATURES = {"catalogManaged", "columnMapping", "deletionVectors", "timestampNtz", "typeWidening", "v2Checkpoint",
                    "vacuumProtocolCheck", "variantShredding", "variantType"}


class DeltaSource(Source):
    """Delta Lake tables, one revision per table version."""

    VERSION = "1.0.0"
    LEVEL = 3
    TESTED = "real"
    SUMMARY = "Delta Lake tables: every version of the transaction log"
    CHECKED_AGAINST = ("https://github.com/delta-io/delta/blob/master/PROTOCOL.md", "2026-12-28")
    MAPPING: ClassVar[tuple[Field, ...]] = (
        Field("data files and deletion vectors", "files"), Field("transaction log", "files"),
        Field("table versions", "revision"), Field("commit time", "revision.time"),
        Field("operation", "revision.message"), Field("schema and partition columns", "imported_from.extra"),
        Field("statistics", "files", "mapped", "inside the log files"), Field("table permissions", kind="not-mapped"),
    )

    tree: Tree | None = None
    _built: list[tuple[Revision, list[str]]] | None = None
    warnings: list[Warn]

    def detect(self, location: str) -> Detection | None:
        try:
            tree = Tree(location, self.context)
        except NotFound:
            return None
        return Detection("delta", tree.location) if self._versions(tree) else None

    @staticmethod
    def _versions(tree: Tree) -> dict[int, str]:
        found = {}
        for path in tree.sizes:
            match = path.startswith(_LOG) and _COMMIT.fullmatch(path[len(_LOG):])
            if match:
                found[int(match[1])] = path
        return found

    @staticmethod
    def _checkpoints(tree: Tree) -> dict[int, list[str]]:
        found: dict[int, dict[int, str]] = {}
        counts: dict[int, int] = {}
        for path in tree.sizes:
            match = path.startswith(_LOG) and _CHECKPOINT.fullmatch(path[len(_LOG):])
            if match:
                version = int(match[1])
                found.setdefault(version, {})[int(match[2] or 1)] = path
                counts[version] = int(match[3] or 1)
        return {v: [p[n] for n in sorted(p)] for v, p in found.items() if len(p) == counts[v]}

    def _actions(self, path: str) -> Iterator[dict[str, Any]]:
        assert self.tree is not None
        for line in self.tree.read(path).splitlines():
            if line.strip():
                action = load_json(line)
                if not isinstance(action, dict):
                    raise Damaged(f"{path} holds something else than actions")
                yield action

    def _checkpoint_actions(self, paths: list[str]) -> Iterator[dict[str, Any]]:
        assert self.tree is not None
        try:
            import pyarrow.parquet as pq
        except ImportError as error:
            raise Unsupported("reading a Delta checkpoint needs pyarrow "
                              '(`pip install "aether-vault-lite[migrate-tables]"`)') from error
        for path in paths:
            table = pq.read_table(io.BytesIO(self.tree.read(path)))
            for row in table.to_pylist():
                yield {key: value for key, value in row.items() if value is not None}

    def _open_table(self, location: str) -> Tree:
        self.tree, self._built, self.warnings, self.reader = Tree(location, self.context), None, [], 0
        if not self._versions(self.tree) and not self._checkpoints(self.tree):
            raise NotFound(f"{location} is not a Delta table (it has no _delta_log)")
        return self.tree

    reader = 0  # the newest reader version the table asks for

    def _check_protocol(self, protocol: dict[str, Any]) -> None:
        """Refuses a reader version newer than the format described; names features this adapter does not know."""
        version = int(protocol.get("minReaderVersion") or 1)
        self.reader = max(self.reader, version)
        if version > _READER_VERSION:
            raise Unsupported(f"this table needs Delta reader version {version}; versions 1 to {_READER_VERSION} are read",
                              next_step="Update Aether-Vault, or copy the folder as plain files with `--from folder`.")
        features = set(protocol.get("readerFeatures") or [])
        unknown = sorted(features - _READER_FEATURES)
        notes = [("newer-format", f"the table uses a feature this version does not know: {name}") for name in unknown]
        if "catalogManaged" in features:
            notes.append(("catalog-managed", "commits the catalog has not published yet are not seen"))
        for code, message in notes:
            if all(w.message != message for w in self.warnings):
                self.warnings.append(Warn(code, message))

    def _history(self) -> list[tuple[Revision, list[str]]]:
        """`(revision, files)` per version that can still be rebuilt, oldest first."""
        if self._built is not None:
            return self._built
        if self.tree is None:
            raise NotFound("no table was opened")
        tree = self.tree
        commits, checkpoints = self._versions(tree), self._checkpoints(tree)
        live: dict[tuple[str, str], str] = {}  # (data file, vector file) -> data file
        schema: dict[str, Any] = {}
        log: list[str] = []
        built: list[tuple[Revision, list[str]]] = []

        def apply(action: dict[str, Any]) -> None:
            nonlocal schema
            if action.get("protocol"):
                self._check_protocol(action["protocol"])
            elif action.get("add"):
                add = action["add"]
                path = unquote(str(add["path"]))
                live[path, _vector(add)] = path
            elif action.get("remove"):
                removed = action["remove"]
                live.pop((unquote(str(removed["path"])), _vector(removed)), None)
            elif action.get("metaData"):
                meta = action["metaData"]
                schema = {"schema": str(meta.get("schemaString", "")),
                          "partition_columns": list(meta.get("partitionColumns") or [])}
            elif action.get("sidecar") or action.get("checkpointMetadata"):
                raise Unsupported("this table's checkpoints use sidecar files, which need the older log files")

        if 0 in commits:
            start = 0
        elif checkpoints:
            start = min(checkpoints)
            for action in self._checkpoint_actions(checkpoints[start]):
                apply(action)
            log = list(checkpoints[start])
            self.warnings.append(Warn("history-cleaned", "versions before the first checkpoint are gone", str(start)))
        else:
            raise Damaged("the log starts after version 0 and there is no checkpoint")
        previous = ""
        for version in range(start, max([*commits, start]) + 1):
            info: dict[str, Any] = {}
            if version in commits:
                for action in self._actions(commits[version]):
                    if action.get("commitInfo"):
                        info = action["commitInfo"]
                    if version > start or 0 in commits:
                        apply(action)
                log = [*log, commits[version]]
            elif version != start:
                raise Damaged(f"version {version} of the log is missing")
            log = log + [p for p in checkpoints.get(version, []) if p not in log]
            files, missing = [], 0
            for (path, vector) in sorted(live):
                for name in (path, vector) if vector else (path,):
                    if name in tree.sizes and safe_path(name):
                        files.append(name)
                    else:
                        missing += 1
            if missing:
                self.warnings.append(Warn("files-cleaned", f"{missing} data files of this version are gone; it is "
                                          "only partially preserved", str(version)))
            operation = str(info.get("operation", ""))
            stamp = info.get("timestamp")
            revision = Revision(str(version), parents=(previous,) if previous else (),
                                time=timestamp(int(stamp), unit="ms") if stamp else "",
                                message=f"Table version {version}" + (f": {operation}" if operation else ""),
                                extra={**schema, **({"operation_parameters": info["operationParameters"]}
                                                    if info.get("operationParameters") else {}),
                                       **({"partial": True} if missing else {})})
            built.append((revision, files + log))
            previous = str(version)
        built[-1] = (Revision(**{**built[-1][0].__dict__, "refs": ("heads/main",)}), built[-1][1])
        self._built = built
        return built

    def inspect(self, location: str, scope: Scope) -> Inspection:
        tree = self._open_table(location)
        chosen = {r.id for r in self.revisions(scope)}
        files = {path for revision, paths in self._history() if revision.id in chosen for path in paths}
        return Inspection("delta", tree.location, version=f"reader version {self.reader}", refs=("heads/main",), revisions=len(chosen), files=len(files),
                          bytes=sum(tree.sizes[p] for p in files), warnings=tuple(self.warnings))

    def revisions(self, scope: Scope, after: str | None = None) -> Iterator[Revision]:
        result = [r for r, _ in self._history() if not scope.since or r.time >= scope.since or r.refs]
        if not scope.history:
            result = result[-1:]
        if after is not None:
            ids = [r.id for r in result]
            result = result[ids.index(after) + 1:] if after in ids else result
        return iter(result)

    def files(self, revision: str) -> Iterator[FileItem]:
        for found, paths in self._history():
            if found.id == revision:
                assert self.tree is not None
                for path in sorted(set(paths)):
                    yield FileItem(path, self.tree.sizes[path], key=path)
                return
        raise NotFound(f"version {revision} of the table is not there")

    def open(self, item: FileItem, offset: int = 0) -> BinaryIO:
        if self.tree is None:
            raise NotFound("no table was opened")
        return self.tree.open(item.key, offset)
