"""The opt-in use of the transfer engine by plain `av fetch` / `av pull` (config key `io_use_for_cli`, off by default).

The CLI hands over the objects it could not get by its own faster paths. They are downloaded with the engine's retries, resume and
verification and land in the repository's object store like any other download."""
from __future__ import annotations

import contextlib
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from av_driver.io.engine import Engine
from av_sdk.storage import RemoteObjects


def download(client: Any, objects_dir: Path, pieces: Mapping[str, int]) -> set[str]:
    """Downloads `pieces` (digest -> size) into `objects_dir/<hh>/<rest>`. Returns the digests that arrived verified; a piece that
    still fails is left for the caller's own path to report."""
    flags = {"range_reads": not client.ranges_ignored, "batch_download": False}
    staging = objects_dir / ".driver-staging"
    staging.mkdir(parents=True, exist_ok=True)
    engine = Engine(RemoteObjects(client, flags), staging, workers=min(8, max(1, len(pieces))))
    done: set[str] = set()
    try:
        futures = {digest: engine.submit(digest, size) for digest, size in pieces.items()}
        for digest, future in futures.items():
            try:
                path = future.result()
            except Exception:
                continue
            target = objects_dir / digest[:2] / digest[2:]
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(path, target)
            done.add(digest)
    finally:
        engine.close()
        with contextlib.suppress(OSError):
            for leftover in staging.iterdir():
                leftover.unlink(missing_ok=True)
            staging.rmdir()
    return done
