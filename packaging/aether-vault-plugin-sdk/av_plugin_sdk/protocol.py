"""The process protocol between AV and a plugin, version 1: one JSON object per line on standard input and output,
file bytes through a private folder. `plugin-protocol-1.0.schema.json` describes the lines, so a plugin can be written
in any language; `serve` is the Python side.

    {"id": 1, "method": "detect", "params": {"location": "x"}}   ->  {"id": 1, "result": {...}} or {"id": 1, "result": null}
    streams (revisions, files, runs)                              ->  {"id": 2, "item": {...}} ... {"id": 2, "done": true}
    failures                                                      ->  {"id": 3, "error": {"code", "message", "next_step"}}
    at any time                                                   ->  {"event": "log", "record": {...}}
"""
from __future__ import annotations

import json
import shutil
import sys
import uuid
from collections.abc import Callable, Iterator
from typing import IO, Any

from .base import Source
from .context import Connection
from .errors import PluginError, Unsupported
from .types import FileItem, Scope

PROTOCOL_VERSION = 1
MAX_LINE = 4 * 1024 * 1024
STREAMS = ("revisions", "files", "runs")


def _calls(source: Source) -> dict[str, Callable[[dict[str, Any]], Any]]:
    def scope(params: dict[str, Any]) -> Scope:
        read: Scope = Scope.from_json(params.get("scope", {}))
        return read

    def connect(params: dict[str, Any]) -> None:
        data = params.get("connection")
        source.connect(Connection(**data) if data else None)

    def detect(params: dict[str, Any]) -> Any:
        found = source.detect(params["location"])
        return found.to_json() if found else None

    def open_file(params: dict[str, Any]) -> dict[str, str]:
        item = FileItem.from_json(params["item"])
        target = source.context.temporary_folder() / uuid.uuid4().hex
        with source.open(item, int(params.get("offset", 0))) as data, open(target, "wb") as out:
            shutil.copyfileobj(data, out, 1024 * 1024)
        return {"file": str(target)}

    return {
        "hello": lambda params: {"protocol": PROTOCOL_VERSION, "mapping": [f.to_json() for f in source.MAPPING]},
        "connect": connect,
        "detect": detect,
        "inspect": lambda params: source.inspect(params["location"], scope(params)).to_json(),
        "revisions": lambda params: (r.to_json() for r in source.revisions(scope(params), params.get("after"))),
        "files": lambda params: (f.to_json() for f in source.files(params["revision"])),
        "runs": lambda params: (r.to_json() for r in source.runs(scope(params), params.get("after"))),
        "open": open_file,
        "close": lambda params: source.close(),
    }


def answers(source: Source, request: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """Every reply line for one request."""
    ident = request.get("id")
    try:
        method = request.get("method")
        call = _calls(source).get(method) if isinstance(method, str) else None
        if call is None:
            raise Unsupported(f"unknown method {method!r}")
        result = call(request.get("params") or {})
        if method in STREAMS:
            for item in result:
                yield {"id": ident, "item": item}
            yield {"id": ident, "done": True}
        else:
            yield {"id": ident, "result": result}
    except PluginError as error:
        yield {"id": ident, "error": error.to_json()}
    except Exception as error:  # noqa: BLE001 - the other side must always get an answer
        yield {"id": ident, "error": PluginError(source.context.redact(f"{type(error).__name__}: {error}")).to_json()}


def serve(source: Source, stdin: IO[str] | None = None, stdout: IO[str] | None = None) -> None:
    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout

    def send(message: dict[str, Any]) -> None:
        stdout.write(json.dumps(message, separators=(",", ":")) + "\n")
        stdout.flush()

    source.context._sink = lambda record: send({"event": "log", "record": record})
    while True:
        line = stdin.readline(MAX_LINE + 1)
        if not line:
            return
        try:
            if len(line) > MAX_LINE:
                raise ValueError("line too long")
            request = json.loads(line)
            if not isinstance(request, dict):
                raise ValueError("not an object")
        except ValueError as error:
            send({"id": None, "error": PluginError(f"bad request: {error}").to_json()})
            return  # the stream can no longer be trusted
        for reply in answers(source, request):
            send(reply)
        if request.get("method") == "close":
            return
