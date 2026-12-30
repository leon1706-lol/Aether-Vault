"""A plugin from others, as a `Source`: its own process with an empty environment and a private folder, one JSON line
each way. This limits mistakes and leaks; it is not a sandbox against code running as the same user."""
from __future__ import annotations

import io
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
from collections.abc import Iterator
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO, NoReturn
from urllib.parse import urlsplit

import av_plugin_sdk
from av_plugin_sdk import Source, errors
from av_plugin_sdk.context import LOG_FIELDS, Connection, Context
from av_plugin_sdk.manifest import Manifest
from av_plugin_sdk.mapping import Field
from av_plugin_sdk.protocol import MAX_LINE, PROTOCOL_VERSION
from av_plugin_sdk.types import Detection, FileItem, Inspection, Revision, RunRecord, Scope

from ..rules.plugins import host_allowed
from . import PluginRefused

TIMEOUT = 300.0
MAX_ITEMS = 2_000_000
MAX_LOGS = 10_000
_KEPT = ("SYSTEMROOT", "SYSTEMDRIVE", "LANG", "LC_ALL")  # Windows cannot start Python without the first two
CONTAINER_IMAGE = "python:3.12-slim"


def clean_environment(private: Path) -> dict[str, str]:
    kept = {name: os.environ[name] for name in _KEPT if name in os.environ}
    return {**kept, "PATH": os.defpath, "TMP": str(private), "TEMP": str(private), "TMPDIR": str(private),
            "HOME": str(private), "USERPROFILE": str(private)}


def command_for(folder: Path, manifest: Manifest, private: Path, *, isolate: str = "") -> list[str]:
    """The command line. With `isolate="docker"` the plugin sees only its own folder and the private one, and has a
    network only when its manifest asks for one."""
    sdk = Path(av_plugin_sdk.__file__).resolve().parents[1]
    runner = Path(__file__).with_name("runner.py")
    executable = folder / manifest.entry
    if isolate == "docker":
        network = "bridge" if manifest.permissions.get("network") else "none"
        return ["docker", "run", "-i", "--rm", "--network", network, "-v", f"{folder}:/plugin:ro", "-v",
                f"{sdk / 'av_plugin_sdk'}:/sdk/av_plugin_sdk:ro", "-v", f"{runner}:/runner.py:ro", "-v",
                f"{private}:/tmp", CONTAINER_IMAGE, "python", "-I", "-X", "utf8", "/runner.py", "/plugin", "/sdk",
                manifest.entry]
    if isolate:
        raise PluginRefused(f"unknown isolation {isolate!r}; use docker", reason="compatibility")
    if executable.is_file():
        if not manifest.permissions.get("subprocess"):
            raise PluginRefused(f"{manifest.id} starts a program but did not ask for it", reason="permission")
        return [str(executable)]
    return [sys.executable, "-I", "-X", "utf8", str(runner), str(folder), str(sdk), manifest.entry]


class _Answer(io.FileIO):
    """A file the plugin wrote into the private folder; removed once read."""

    def close(self) -> None:
        if not self.closed:
            super().close()
            Path(str(self.name)).unlink(missing_ok=True)


class PluginSource(Source):
    VERSION: str = "0"
    FILES: dict[str, str] = {}  # the installed package files by name, set when it is started from the store

    def __init__(self, folder: Path, manifest: Manifest, context: Context | None = None, *, isolate: str = "",
                 timeout: float = TIMEOUT, command: list[str] | None = None) -> None:
        super().__init__(context or Context(adapter=manifest.id))
        if manifest.kind not in ("source", "storage"):
            raise PluginRefused(f"{manifest.id} is a {manifest.kind} plugin, not a source", reason="compatibility")
        self.manifest, self.folder, self.timeout, self.isolate = manifest, folder, timeout, isolate
        self._private = Path(tempfile.mkdtemp(prefix="av-plugin-"))
        self._command = command
        self._process: subprocess.Popen[bytes] | None = None
        self._lines: queue.Queue[bytes] = queue.Queue(maxsize=256)
        self._next = 0
        self._logs = 0

    # -- the pipe -------------------------------------------------------------

    def _start(self) -> subprocess.Popen[bytes]:
        if self._process:
            return self._process
        command = self._command or command_for(self.folder, self.manifest, self._private, isolate=self.isolate)
        environment = None if self.isolate else clean_environment(self._private)
        try:
            process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                       stderr=subprocess.DEVNULL, env=environment, cwd=self._private)
        except OSError as error:
            raise self._failed(f"cannot be started: {error}") from error
        self._process = process
        threading.Thread(target=self._read, args=(process,), daemon=True, name="av-plugin-reader").start()
        hello = self._ask("hello", {})
        if hello.get("protocol") != PROTOCOL_VERSION:
            raise self._failed("speaks another protocol version")
        # what the report says is kept or lost; a plugin without the table is reported without it
        rows = (hello.get("mapping") or [])[:1000]
        self.__dict__["MAPPING"] = tuple(self._built(Field, row) for row in rows)  # per process, not per class
        return process

    def _read(self, process: subprocess.Popen[bytes]) -> None:
        assert process.stdout
        while True:
            try:
                line = process.stdout.readline(MAX_LINE + 1)
            except (OSError, ValueError):
                line = b""
            while self._process is process:  # a full queue holds the plugin back instead of filling memory
                try:
                    self._lines.put(line, timeout=0.5)
                    break
                except queue.Full:
                    continue
            if not line or len(line) > MAX_LINE or self._process is not process:
                return

    def _failed(self, what: str) -> errors.PluginError:
        self._stop()
        return errors.PluginError(f"the plugin {self.manifest.id} {what}",
                                  next_step=f"Run `av plugin doctor` and report it to {self.manifest.publisher}.")

    def _messages(self, method: str, params: dict[str, Any]) -> Iterator[dict[str, Any]]:
        self._next += 1
        ident = self._next
        process = self._process
        assert process and process.stdin
        try:
            process.stdin.write(json.dumps({"id": ident, "method": method, "params": params}).encode() + b"\n")
            process.stdin.flush()
        except OSError as error:
            raise self._failed(f"stopped before {method}") from error
        while True:
            try:
                line = self._lines.get(timeout=self.timeout)
            except queue.Empty as error:
                raise self._failed(f"did not answer {method} within {self.timeout:g} s") from error
            if not line:
                raise self._failed(f"stopped during {method}")
            try:
                if len(line) > MAX_LINE:
                    raise ValueError
                message = json.loads(line)
                if not isinstance(message, dict):
                    raise ValueError
            except (ValueError, RecursionError) as error:
                raise self._failed("wrote something that is not a protocol line") from error
            if message.get("event") == "log":
                self._log(message.get("record"))
                continue
            if message.get("id") != ident:
                raise self._failed("answered a question that was not asked")
            if "error" in message:
                error_data = message["error"] if isinstance(message["error"], dict) else {}
                raise errors.from_json({key: self.context.redact(str(value)) for key, value in error_data.items()})
            yield message
            if "item" not in message:
                return

    def _log(self, record: Any) -> None:
        self._logs += 1
        if self._logs <= MAX_LOGS and isinstance(record, dict):
            fields = {key: record[key] for key in LOG_FIELDS if key in record and key not in ("migration", "adapter")}
            self.context.log(str(record.get("message", ""))[:2000], **fields)

    def _ask(self, method: str, params: dict[str, Any]) -> Any:
        return next(self._messages(method, params)).get("result")

    def _call(self, method: str, params: dict[str, Any]) -> Any:
        self._start()
        return self._ask(method, params)

    def _stream(self, method: str, params: dict[str, Any]) -> list[Any]:
        """Read whole: the plugin answers one request at a time, and `open` is called while the items are used."""
        self._start()
        items: list[Any] = []
        for message in self._messages(method, params):
            if "item" in message:
                items.append(message["item"])
                if len(items) > MAX_ITEMS:
                    raise self._failed(f"sent more than {MAX_ITEMS} items")
        return items

    def _stop(self) -> None:
        process, self._process = self._process, None
        self._lines = queue.Queue(maxsize=256)
        if not process:
            return
        process.kill()
        process.wait()
        for pipe in filter(None, (process.stdin, process.stdout)):
            try:
                pipe.close()
            except OSError:  # pragma: no cover - a half-written line to a process that is gone
                pass

    # -- the contract ---------------------------------------------------------

    def _built(self, kind: Any, data: Any) -> Any:
        try:
            return kind.from_json(data)
        except (TypeError, ValueError, KeyError, AttributeError) as error:
            raise self._failed(f"sent a {kind.__name__} that cannot be read") from error

    def _refuse(self, why: str) -> NoReturn:
        from . import manager

        manager.audit("refused", self.manifest.id, reason="permission", message=why)
        raise PluginRefused(why, reason="permission")

    def connect(self, connection: Connection | None) -> None:
        if connection and connection.kind not in self.manifest.permissions.get("connections", ()):
            self._refuse(f"{self.manifest.id} did not ask for a {connection.kind} connection")
        if connection and connection.url:
            host = urlsplit(connection.url).hostname or ""
            if not host_allowed(self.manifest.permissions.get("network", ()), host):
                self._refuse(f"{self.manifest.id} did not declare the address {host!r}")
        super().connect(connection)
        data = {**connection.to_json(), "secret": connection.secret} if connection else None
        self._call("connect", {"connection": data})

    def detect(self, location: str) -> Detection | None:
        found = self._call("detect", {"location": location})
        return self._built(Detection, found) if found else None

    def inspect(self, location: str, scope: Scope) -> Inspection:
        result = self._call("inspect", {"location": location, "scope": scope.to_json()})
        inspection: Inspection = self._built(Inspection, result)
        return inspection

    def revisions(self, scope: Scope, after: str | None = None) -> Iterator[Revision]:
        for item in self._stream("revisions", {"scope": scope.to_json(), "after": after}):
            yield self._built(Revision, item)

    def files(self, revision: str) -> Iterator[FileItem]:
        for item in self._stream("files", {"revision": revision}):
            yield self._built(FileItem, item)

    def runs(self, scope: Scope, after: str | None = None) -> Iterator[RunRecord]:
        for item in self._stream("runs", {"scope": scope.to_json(), "after": after}):
            yield self._built(RunRecord, item)

    def open(self, item: FileItem, offset: int = 0) -> BinaryIO:
        answer = self._call("open", {"item": item.to_json(), "offset": offset})
        try:
            named = str(answer["file"])
            path = self._private / PurePosixPath(named).relative_to("/tmp") if self.isolate else Path(named)
            # only a plain file inside the private folder: never a link to something else on this computer
            if path.is_symlink() or not path.resolve().is_relative_to(self._private.resolve()) or not path.is_file():
                raise ValueError(named)
            return _Answer(path, "r")
        except (TypeError, KeyError, ValueError, OSError) as error:
            raise self._failed("named a file outside its private folder") from error

    def close(self) -> None:
        if self._process:
            try:
                self._ask("close", {})
            except errors.PluginError:
                pass
        self._stop()
        shutil.rmtree(self._private, ignore_errors=True)
