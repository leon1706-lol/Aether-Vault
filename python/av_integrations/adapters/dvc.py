"""A DVC project: its Git history, with the data of every commit taken from DVC's cache or default remote. DVC itself
is not needed, and neither the repository nor the cache is written."""
from __future__ import annotations

import configparser
import dataclasses
import hashlib
import io
from collections.abc import Iterator
from pathlib import Path
from typing import Any, BinaryIO

from av_integrations import remotes_io
from av_plugin_sdk.errors import Damaged, NotFound
from av_plugin_sdk.mapping import Field
from av_plugin_sdk.testing import safe_path
from av_plugin_sdk.types import Detection, FileItem, Inspection, Scope, Warn

from ..core.limits import load_json
from ..core.yamlfile import load_yaml
from .git import GitSource

_DOCUMENT_LIMIT = 16 * 1024 * 1024
_REMOTE_BLOCK = 4 * 1024 * 1024


class _Remote(io.RawIOBase):
    def __init__(self, source: Any, path: str, version: str, start: int, size: int) -> None:
        self.source, self.path, self.version, self.at, self.size = source, path, version, start, size

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int:
        length = min(len(buffer), self.size - self.at, _REMOTE_BLOCK)
        if length <= 0:
            return 0
        data = self.source.read(self.path, self.version, self.at, length)
        buffer[:len(data)] = data
        self.at += len(data)
        return len(data)


class DvcSource(GitSource):
    """DVC projects: the data of every Git revision, with params and metrics."""

    VERSION = "1.0.0"
    SUMMARY = "DVC, with its Git history"
    CHECKED_AGAINST = ("https://doc.dvc.org/user-guide/project-structure/internal-files", "2026-12-29")
    newer: frozenset[tuple[str, str]] = frozenset()  # lock files written in a schema this adapter does not know
    MAPPING = GitSource.MAPPING + (
        Field("tracked data", "file"), Field(".dvc and dvc.lock files", "file"),
        Field("params, metrics and plots files", "file"), Field("pipeline definition", "file"),
        Field("remote settings", "file", "source-metadata", "kept as written; no sign-in is copied"),
        Field("experiments outside branches", kind="not-mapped"),
    )

    def detect(self, location: str) -> Detection | None:
        if not (Path(location) / ".dvc").is_dir() or not self._open_repository(location):
            return None
        return Detection("dvc", str(self.root))

    # -- where the data is ------------------------------------------------------------------------------------------

    def _config(self) -> dict[str, str]:
        """`cache.dir` and the url of the default remote, from `.dvc/config` and `config.local`."""
        assert self.root is not None
        parser = configparser.ConfigParser(interpolation=None, strict=False)
        for name in ("config", "config.local"):
            path = self.root / ".dvc" / name
            if path.is_file():
                try:
                    parser.read_string(path.read_text(encoding="utf-8"))
                except (configparser.Error, UnicodeDecodeError) as error:
                    raise Damaged(f".dvc/{name} cannot be read") from error
        found: dict[str, str] = {}
        if parser.has_option("cache", "dir"):
            found["cache"] = parser.get("cache", "dir")
        remote = parser.get("core", "remote", fallback="")
        for section in parser.sections():
            if section.strip("'\"").replace('"', "") == f"remote {remote}":
                found["remote"] = parser.get(section, "url", fallback="")
        return found

    def _cache(self) -> Path:
        assert self.root is not None
        configured = self._config().get("cache")
        return (self.root / ".dvc" / configured).resolve() if configured else self.root / ".dvc" / "cache"

    @staticmethod
    def _places(md5: str) -> list[str]:
        """Below a cache or remote: the layout of DVC 3, then the one before."""
        name, suffix = (md5[:-4], ".dir") if md5.endswith(".dir") else (md5, "")
        if len(name) != 32 or any(c not in "0123456789abcdef" for c in name):
            raise Damaged(f"'{md5[:40]}' is not an MD5")
        return [f"files/md5/{name[:2]}/{name[2:]}{suffix}", f"{name[:2]}/{name[2:]}{suffix}"]

    def _locate(self, md5: str) -> tuple[str, Any, str, int] | None:
        """`(layout, where, version, size)`: a path in the cache, else an entry of the default remote."""
        cache = self._cache()
        for place in self._places(md5):
            path = cache / place
            if path.is_file():
                return place, path, "", path.stat().st_size
        url = self._config().get("remote", "")
        if not url:
            return None
        if "://" not in url:
            assert self.root is not None
            url = str((self.root / ".dvc" / url).resolve())
        try:
            remote = remotes_io.open_source(url)
            for place in self._places(md5):
                entry = remote.stat(place)
                if entry:
                    return place, remote, entry.version, entry.size
        except remotes_io.SourceError as error:
            self.context.log(f"the DVC remote cannot be used: {error}", step="remote")
        return None

    def _stream(self, where: Any, place: str, version: str, size: int, offset: int) -> BinaryIO:
        if isinstance(where, Path):
            handle = open(where, "rb")
            handle.seek(offset)
            return handle
        return io.BufferedReader(_Remote(where, place, version, offset, size))

    # -- what a commit tracks ----------------------------------------------------------------------------------------

    def _outputs(self, documents: dict[str, bytes]) -> Iterator[tuple[str, str]]:
        """`(path in the project, md5)` of every tracked output named by the `.dvc` and `dvc.lock` files."""
        for name, data in sorted(documents.items()):
            folder = name.rsplit("/", 1)[0] + "/" if "/" in name else ""
            document = load_yaml(data, name)
            if name.endswith("dvc.lock"):
                if str(document.get("schema") or "2.0") != "2.0":
                    self.newer |= {(name, str(document["schema"]))}
                stages = document.get("stages", document)
                outs = [o for stage in stages.values() if isinstance(stage, dict) for o in stage.get("outs") or []] \
                    if isinstance(stages, dict) else []
            else:
                outs = document.get("outs") or []
                if isinstance(document.get("wdir"), str):
                    folder = folder + document["wdir"].strip("/") + "/"
            for out in outs:
                if isinstance(out, dict) and isinstance(out.get("path"), str) and isinstance(out.get("md5"), str):
                    path = folder + out["path"]
                    if safe_path(path):
                        yield path, out["md5"]
                    else:
                        self.context.log("an output leads out of the project and is left out", item=path, step="read")

    def _data(self, path: str, md5: str) -> Iterator[FileItem]:
        entries = [("", md5)]
        if md5.endswith(".dir"):
            found = self._locate(md5)
            if not found:
                yield FileItem(path, 0, key=f"dvc-missing:{md5}")
                return
            with self._stream(found[1], found[0], found[2], found[3], 0) as data:
                content = data.read(_DOCUMENT_LIMIT + 1)
            if hashlib.md5(content, usedforsecurity=False).hexdigest() != md5[:-4]:
                raise Damaged(f"the list of the folder {path} is damaged in the cache")
            listed = load_json(content)
            try:
                entries = [("/" + str(row["relpath"]), str(row["md5"])) for row in listed]
            except (TypeError, KeyError) as error:
                raise Damaged(f"the list of the folder {path} has another form than expected") from error
        for relative, digest in entries:
            full = path + relative
            if not safe_path(full):
                raise Damaged(f"the folder {path} lists a path that leads out of it")
            found = self._locate(digest)
            if not found:
                yield FileItem(full, 0, key=f"dvc-missing:{digest}")
                continue
            # the layout before DVC 3 hashed text files with their line ends rewritten, so its MD5 cannot be checked
            hashes = {"md5": digest} if found[0].startswith("files/md5/") else {}
            yield FileItem(full, found[3], hashes, key=f"dvc:{digest}")

    def files(self, revision: str) -> Iterator[FileItem]:
        documents: dict[str, bytes] = {}
        tracked: list[FileItem] = []
        for item in super().files(revision):
            tracked.append(item)
            if (item.path.endswith(".dvc") or item.path.endswith("dvc.lock")) and not item.path.startswith(".dvc/"):
                if item.size > _DOCUMENT_LIMIT:
                    raise Damaged(f"{item.path} is too large")
                with self.open(item) as data:
                    documents[item.path] = data.read()
        yield from tracked
        taken = {item.path for item in tracked}
        for path, md5 in self._outputs(documents):
            for item in self._data(path, md5):
                if item.path not in taken:
                    taken.add(item.path)
                    yield item

    def open(self, item: FileItem, offset: int = 0) -> BinaryIO:
        kind, _, md5 = item.key.partition(":")
        if kind == "dvc":
            found = self._locate(md5)
            if found:
                return self._stream(found[1], found[0], found[2], found[3], offset)
        if kind in ("dvc", "dvc-missing"):
            raise NotFound(f"the data of {item.path} is neither in the DVC cache nor in its remote",
                           next_step="Run `dvc fetch --all-commits` there, then `av migrate resume`.")
        return super().open(item, offset)

    def inspect(self, location: str, scope: Scope) -> Inspection:
        self.newer = frozenset()
        seen = super().inspect(location, scope)
        missing = {item.path for ref in self._refs() for item in self.files(ref) if item.key.startswith("dvc-missing:")}
        data = {item.key: item.size for ref in self._refs() for item in self.files(ref) if item.key.startswith("dvc:")}
        warnings = seen.warnings + tuple(Warn("dvc-missing", "data is not in the cache; `dvc fetch --all-commits` gets it",
                                              path) for path in sorted(missing))
        warnings += tuple(Warn("newer-format", f"written in lock schema {schema}, which is newer than 2.0; check the "
                                               "result", name) for name, schema in sorted(self.newer))
        return dataclasses.replace(seen, platform="dvc", bytes=seen.bytes + sum(data.values()), warnings=warnings)
