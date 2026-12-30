"""Weights & Biases: offline run folders (`wandb/`), read directly, and the service through the `wandb` package."""
from __future__ import annotations

import base64
import binascii
import json
import re
import struct
import zlib
from collections.abc import Iterator
from pathlib import Path
from typing import Any, BinaryIO, ClassVar

from av_plugin_sdk.errors import Damaged, NotFound, Unsupported
from av_plugin_sdk.mapping import Field, timestamp
from av_plugin_sdk.testing import safe_path
from av_plugin_sdk.types import Detection, FileItem, RunRecord, Scope, Warn

from ..core.http import Http, stream_of
from .runsource import RunSource, inside, local_item, series_of
from .tfevents import fields

_ADDRESS = re.compile(r"wandb://([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)")
_BLOCK, _HEADER, _MAX_RECORD = 32 * 1024, 7, 256 * 1024 * 1024


def log_records(handle: BinaryIO, name: str) -> Iterator[bytes]:
    """The records of a `.wandb` file (a LevelDB log after a 7 byte header). Stops at a record cut off at the end."""
    head = handle.read(_HEADER)
    if len(head) < _HEADER or head[:4] != b":W&B":
        raise Damaged(f"{name} is not a W&B run file")
    at, parts = _HEADER, b""
    while True:
        left = _BLOCK - at % _BLOCK
        if left < _HEADER:
            at += len(handle.read(left))
        header = handle.read(_HEADER)
        if len(header) < _HEADER:
            return
        check, length, kind = struct.unpack("<IHB", header)
        data = handle.read(length)
        at += _HEADER + len(data)
        if len(data) < length:
            return
        if zlib.crc32(data, zlib.crc32(bytes([kind]))) != check or kind not in (1, 2, 3, 4):
            raise Damaged(f"a record in {name} is damaged")
        parts = data if kind in (1, 2) else parts + data
        if len(parts) > _MAX_RECORD:
            raise Damaged(f"a record in {name} is too large")
        if kind in (1, 4):
            yield parts


def _parts(data: Any) -> dict[int, list[Any]]:
    found: dict[int, list[Any]] = {}
    if not isinstance(data, bytes):
        raise Damaged("a record in a W&B run file has another form than expected")
    for number, _, value in fields(data):
        found.setdefault(number, []).append(value)
    return found


def _text(found: dict[int, list[Any]], number: int) -> str:
    value = found.get(number, [b""])[-1]
    return value.decode("utf-8", "replace") if isinstance(value, bytes) else str(value)


def _value(text: str) -> Any:
    try:
        return json.loads(text)
    except (ValueError, RecursionError):
        return text


def _items(found: dict[int, list[Any]], number: int) -> Iterator[tuple[str, Any]]:
    """`(key, value)` of the repeated items in field `number`; a nested key is joined with dots."""
    for raw in found.get(number, []):
        item = _parts(raw)
        key = _text(item, 1) or ".".join(part.decode("utf-8", "replace") for part in item.get(2, []))
        yield key, _value(_text(item, 16))


class OfflineRun:
    """What the records of one run file add up to."""

    def __init__(self) -> None:
        self.run: dict[int, list[Any]] = {}
        self.config: dict[str, Any] = {}
        self.summary: dict[str, Any] = {}
        self.history: dict[str, list[tuple[int, Any, str]]] = {}
        self.exit: int | None = None

    def add(self, record: bytes) -> None:
        try:
            self._add(_parts(record))
        except (TypeError, ValueError, OverflowError, struct.error) as error:
            raise Damaged("a record in a W&B run file has another form than expected") from error

    def _add(self, found: dict[int, list[Any]]) -> None:
        if 17 in found:
            self.run = _parts(found[17][-1])
            for key, value in _items(_parts(self.run.get(4, [b""])[-1]), 1):
                self.config[key] = value
        if 5 in found:
            for key, value in _items(_parts(found[5][-1]), 1):
                self.config[key] = value
        if 3 in found:
            for key, value in _items(_parts(found[3][-1]), 1):
                self.summary[key] = value
        if 2 in found:
            body = _parts(found[2][-1])
            row = dict(_items(body, 1))
            step = row.get("_step", _parts(body.get(2, [b""])[-1]).get(1, [0])[-1])
            when = row.get("_timestamp")
            time = timestamp(float(when)) if when else ""
            for key, value in row.items():
                if not key.startswith("_"):
                    self.history.setdefault(key, []).append((int(step), value, time))
        if 18 in found:
            self.exit = int(_parts(found[18][-1]).get(1, [0])[-1])


def _plain_config(config: dict[str, Any]) -> dict[str, Any]:
    return {k: v["value"] if isinstance(v, dict) and set(v) <= {"value", "desc"} and "value" in v else v
            for k, v in config.items() if not k.startswith("_")}


class WandbSource(RunSource):
    """Weights & Biases runs, metric history and artifacts."""

    PLATFORM = "wandb"
    VERSION = "1.0.0"
    LEVEL = 3
    TESTED = "recorded"
    SUMMARY = "Weights & Biases: offline run folders, or projects on the service"
    CHECKED_AGAINST = ("https://docs.wandb.ai/ref/python/public-api/", "2026-12-28")
    MAPPING: ClassVar[tuple[Field, ...]] = (
        Field("run id", "run.id", "source-metadata"), Field("run name", "run.name"), Field("project", "run.experiment"),
        Field("state or exit code", "run.status"), Field("start time", "run.started"), Field("config", "run.params"),
        Field("full history", "run.metrics"), Field("tags, group, job type", "run.tags"),
        Field("run files and artifacts", "files"), Field("git commit", "run.commit"),
        Field("summary, notes, artifact versions and aliases", "run.extra", "source-metadata"),
        Field("history values that are not numbers", "run.extra.not_finite", "lossy", "counted, not plotted"),
        Field("sweeps", "run.extra.sweep", "source-metadata"),
        Field("report names and addresses", "run.extra.project_reports", "source-metadata"),
        Field("report contents and dashboards", kind="not-mapped"), Field("system metrics", kind="not-mapped"),
    )

    api: Any = None
    target = ""
    _http: Any = None

    def _folders(self, root: Path) -> list[Path]:
        for base in (root, root / "wandb"):
            if base.is_dir():
                found = sorted(p for p in base.iterdir() if p.is_dir() and p.name.startswith(("run-", "offline-run-"))
                               and any(p.glob("run-*.wandb")))
                if found:
                    return found
        return []

    def detect(self, location: str) -> Detection | None:
        if _ADDRESS.fullmatch(location):
            return Detection("wandb", location, needs_auth=True)
        root = Path(location)
        return Detection("wandb", str(root.resolve())) if self._folders(root) else None

    def _open_location(self, location: str) -> str:
        match = _ADDRESS.fullmatch(location)
        if match:
            self.root, self.target = None, f"{match[1]}/{match[2]}"
            return location
        folders = self._folders(Path(location))
        if not folders:
            raise NotFound(f"{location} has no W&B run folders")
        self.root, self.target = folders[0].parent.resolve(), ""
        return str(Path(location).resolve())

    def _runs(self, scope: Scope) -> Iterator[RunRecord]:
        if self.root is None:
            yield from self._online()
            return
        for folder in self._folders(self.root):
            yield self._offline(folder)

    def _offline(self, folder: Path) -> RunRecord:
        assert self.root is not None
        state = OfflineRun()
        for path in sorted(folder.glob("run-*.wandb")):
            if path.is_symlink():
                continue
            with open(path, "rb") as handle:
                for record in log_records(handle, path.name):
                    state.add(record)
        found = state.run
        name = _text(found, 1) or folder.name.rpartition("-")[2]
        artifacts = []
        for path in sorted((folder / "files").rglob("*")) + sorted(folder.glob("run-*.wandb")):
            relative = path.relative_to(folder).as_posix()
            if inside(self.root, path.relative_to(self.root).as_posix()) and safe_path(relative):
                artifacts.append(local_item(self.root, path, relative))
        series, unplotted = series_of(state.history)
        started = _parts(found.get(17, [b""])[-1])
        seconds = started.get(1, [0])[-1]
        git = _parts(found.get(21, [b""])[-1])
        tags = {tag: "" for tag in (v.decode("utf-8", "replace") for v in found.get(10, []))}
        tags.update(self._extra(group=_text(found, 6), job_type=_text(found, 7)))
        status = "unfinished" if state.exit is None else "finished" if state.exit == 0 else "failed"
        return RunRecord(name, _text(found, 8) or name, _text(found, 3), status,
                         timestamp(int(seconds)) if seconds else "", "", _plain_config(state.config), tags, series,
                         tuple(artifacts), "", _text(git, 2),
                         self._extra(summary={k: v for k, v in state.summary.items() if not k.startswith("_")},
                                     notes=_text(found, 9), not_finite=unplotted))

    # The service

    def _api(self) -> Any:
        if self.api is None:
            try:
                import wandb  # type: ignore[import-not-found]
            except ImportError as error:
                raise Unsupported("reading from the W&B service needs the `wandb` package "
                                  '(`pip install "aether-vault-lite[migrate-wandb]"`)') from error
            connection = self.context.connection
            options: dict[str, Any] = {"api_key": connection.secret} if connection and connection.secret else {}
            if connection and connection.url:
                options["overrides"] = {"base_url": connection.url}
            self.api = wandb.Api(**options)
        return self.api

    def _files(self, listed: Any, prefix: str) -> Iterator[FileItem]:
        for file in listed:
            name = prefix + str(file.name)
            if not safe_path(name):
                raise Damaged(f"the service lists a file named {name[:80]!r}, which is not a usable name")
            try:
                digest = base64.b64decode(str(file.md5 or ""), validate=True).hex()
            except (binascii.Error, ValueError):
                digest = ""
            yield FileItem(name, int(file.size), {"md5": digest} if len(digest) == 32 else {}, key="url:" + str(file.url))

    def _reports(self) -> list[dict[str, str]]:
        try:
            return [{key: str(getattr(report, key, "") or "") for key in ("display_name", "description", "url")}
                    for report in self._api().reports(self.target)]
        except Exception as error:  # the package calls this interface a beta that will change
            self.context.log(f"the reports of the project cannot be listed: {type(error).__name__}", step="read")
            return []

    def _sweep(self, run: Any) -> dict[str, Any]:
        name = str(getattr(run, "sweep_name", "") or "")
        if not name:
            return {}
        try:
            return {"id": name, "name": str(run.sweep.name), "config": dict(run.sweep.config)}
        except Exception as error:  # a deleted sweep still leaves its id on the run
            self.context.log(f"a sweep cannot be read: {type(error).__name__}", item=name, step="read")
            return {"id": name}

    def _online(self) -> Iterator[RunRecord]:
        reports = self._reports()
        for run in sorted(self._api().runs(self.target), key=lambda r: (str(r.created_at), str(r.id))):
            history: dict[str, list[tuple[int, Any, str]]] = {}
            for row in run.scan_history():
                when = row.get("_timestamp")
                time = timestamp(float(when)) if when else ""
                for key, value in row.items():
                    if not key.startswith("_") and value is not None:
                        history.setdefault(key, []).append((int(row.get("_step", 0)), value, time))
            series, unplotted = series_of(history)
            artifacts = list(self._files(run.files(), "files/"))
            versions = []
            for artifact in run.logged_artifacts():
                folder = str(artifact.name).replace(":", "-")
                versions.append({"name": str(artifact.name), "type": str(artifact.type),
                                 "aliases": list(artifact.aliases)})
                artifacts += self._files(artifact.files(), f"artifacts/{folder}/")
            metadata = run.metadata or {}
            tags = {str(tag): "" for tag in run.tags or []}
            tags.update(self._extra(group=getattr(run, "group", ""), job_type=getattr(run, "job_type", "")))
            summary = {k: v for k, v in dict(run.summary).items() if not str(k).startswith("_")}
            yield RunRecord(str(run.id), str(run.name), self.target, str(run.state),
                            timestamp(str(run.created_at)) if run.created_at else "", "",
                            _plain_config(dict(run.config)), tags, series, tuple(artifacts), "",
                            str((metadata.get("git") or {}).get("commit", "")),
                            self._extra(summary=summary, notes=getattr(run, "notes", ""), artifact_versions=versions,
                                        not_finite=unplotted, sweep=self._sweep(run), project_reports=reports))
            reports = []  # the project's, so once
        self.warnings = [Warn("service", "report contents and dashboards stay in Weights & Biases", self.target)]

    def open(self, item: FileItem, offset: int = 0) -> BinaryIO:
        if not item.key.startswith("url:"):
            return super().open(item, offset)
        if self._http is None:
            connection = self.context.connection
            headers = {}
            if connection and connection.secret:
                headers["Authorization"] = "Basic " + base64.b64encode(f"api:{connection.secret}".encode()).decode()
            self._http = self.context.http or Http((connection.url if connection else "") or "https://api.wandb.ai",
                                                   headers=headers,
                                                   allow_private=bool(connection) and
                                                   connection.options.get("allow_private") == "true")  # type: ignore[union-attr]
        return stream_of(self._http, item.key[4:], offset)

