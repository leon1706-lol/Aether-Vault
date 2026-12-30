"""Git LFS custom transfer agent (standalone): JSON lines on standard input and output, one request at a time."""
from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Iterable
from pathlib import Path
from typing import Any, TextIO

from .store import BridgeError, Store, oid_name

NAME = "aether-vault"


def serve(repo_root: Path, lines: Iterable[str], out: TextIO, temporary: Path) -> None:
    """Answers until `terminate` or the end of input. An upload is answered only once its commit is on disk."""

    def say(**message: Any) -> None:
        out.write(json.dumps(message) + "\n")
        out.flush()

    store: Store | None = None
    for line in lines:
        if not line.strip():
            continue
        request = json.loads(line)
        event = request.get("event")
        if event == "init":
            try:
                store = Store(repo_root, "git-lfs")
                store.fold()  # what a stopped session left behind
                say()
            except Exception as error:  # git-lfs shows the message; a traceback would break the protocol
                say(error={"code": 1, "message": str(error)})
        elif event == "terminate":
            break
        elif event in ("upload", "download") and store is not None:
            oid, size = str(request.get("oid", "")), int(request.get("size") or 0)
            try:
                answer: dict[str, Any] = {}
                if event == "upload":
                    store.add(oid_name(oid), Path(request["path"]), expected=oid)
                else:
                    temporary.mkdir(parents=True, exist_ok=True)
                    handle, name = tempfile.mkstemp(dir=temporary)
                    os.close(handle)
                    store.write(oid_name(oid), Path(name), expected=oid)
                    answer["path"] = name
                say(event="progress", oid=oid, bytesSoFar=size, bytesSinceLast=size)
                say(event="complete", oid=oid, **answer)
            except Exception as error:  # reported for this file; the others go on
                say(event="complete", oid=oid, error={"code": 2, "message": str(error)})
        else:
            raise BridgeError(f"git-lfs sent '{event}' before `init`, or a request this version does not know")
    if store is not None:
        store.fold()
