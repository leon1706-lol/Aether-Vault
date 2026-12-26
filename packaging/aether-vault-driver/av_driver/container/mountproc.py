"""One mount in its own process, described by a JSON file: what the Kubernetes node plugin and the helper container run.

The credential is read from a file, never from arguments or the environment, and read again when the file changes."""
from __future__ import annotations

import json
import os
import signal
import sys
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from av_driver.core.files import atomic_write_json
from av_driver.fs.manager import MountManager
from av_sdk import storage

RENEW_SECONDS = 5.0


def _credential(path: str | None) -> str | None:
    if not path:
        return None
    try:
        return Path(path).read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def serve(spec: dict[str, Any], stop: threading.Event, manager: MountManager | None = None, every: float = RENEW_SECONDS) -> int:
    """Mounts, writes the outcome to `status_file`, holds the mount until `stop`, unmounts. Returns the exit code."""
    status = Path(spec["status_file"])
    held = manager or MountManager()
    secret_file = spec.get("credential_file")
    token = _credential(secret_file)
    repo = dict(spec["repo"])
    if spec.get("allow_insecure"):
        storage.allow_insecure(repo["url"])
    if token:
        repo["token"] = token
    try:
        own = ("status_file", "credential_file", "allow_insecure", "version")
        os.makedirs(spec["path"], exist_ok=True)
        record = held.mount({**{k: v for k, v in spec.items() if k not in own}, "repo": repo})
    except storage.StorageError as error:  # a DriverError, or what opening the repository raised
        atomic_write_json(status, {"version": 1, "ok": False, "reason": str(error.reason or error.code), "error": str(error)})
        return getattr(error, "exit_code", 1)
    outcome = {"version": 1, "ok": True, "id": record["id"], "commit": record["commit"], "path": record["path"]}
    atomic_write_json(status, outcome)
    try:
        while not stop.wait(every):
            fresh = _credential(secret_file)
            if fresh and fresh != token:
                token = fresh
                held.renew(record["id"], fresh)
            atomic_write_json(status, {**outcome, "totals": held.totals()})  # what the node plugin's metrics add up
    finally:
        held.unmount(record["id"])
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if len(arguments) != 1:
        print("usage: python -m av_driver.container.mountproc SPEC.json", file=sys.stderr)
        return 2
    spec = json.loads(Path(arguments[0]).read_text(encoding="utf-8"))
    stop = threading.Event()
    for name in ("SIGTERM", "SIGINT"):
        signal.signal(getattr(signal, name), lambda *_: stop.set())
    return serve(spec, stop)


if __name__ == "__main__":  # pragma: no cover - the entry point; `main` is tested directly
    sys.exit(main())
