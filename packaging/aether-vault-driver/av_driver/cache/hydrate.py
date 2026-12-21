"""Filling a local repository's own object store with the pieces a mount needs, like `av fetch`, so the repository stays usable
without the Driver. Every byte comes through the verified cache first."""
from __future__ import annotations

import contextlib
import os
import shutil
import threading
from collections.abc import Mapping

from av_driver.cache.service import ObjectService
from av_driver.rules import admission
from av_sdk.storage import LocalObjects


def hydrate_local(local: LocalObjects, service: ObjectService, pieces: Mapping[str, int], cls: int = admission.BACKGROUND) -> dict[str, int]:
    """Copies each piece the repository lacks from the verified cache (downloading it first when needed). Existing objects are
    never touched. Returns {"present": n, "added": n}."""
    report = {"present": 0, "added": 0}
    for digest, size in pieces.items():
        target = local.local_path(digest)
        if target.is_file():
            report["present"] += 1
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + f".tmp.{os.getpid()}.{threading.get_ident()}")
        try:
            with service.get(digest, size, cls) as lease:
                shutil.copyfile(lease.path, tmp)
            os.replace(tmp, target)
        finally:
            with contextlib.suppress(OSError):
                tmp.unlink()
        report["added"] += 1
    return report
