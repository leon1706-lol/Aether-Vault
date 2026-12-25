"""Moving many small pieces at once. Uploads are the commit writer's own, which already runs in parallel."""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from av_driver.io.limiter import Limiter

SMALL_PIECE = 1 << 20
BATCH_FILES = 200  # objects asked for in one request
BATCH_FROM = 8  # fewer small pieces are not worth a request of their own


def fetch_batch(client: Any, pieces: Mapping[str, int], dest_dir: Path, limiter: Limiter | None = None) -> set[str]:
    """Fetches small pieces in one request through the registry client's `download_objects_batch`, which verifies every
    frame against its own hash before it publishes it. Returns the digests that are now in `dest_dir`; the caller fetches the
    rest one by one. `pieces` maps digest to size."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    ready = {d for d in pieces if (dest_dir / d).is_file()}
    wanted = {d: dest_dir / d for d in pieces if d not in ready}
    if not wanted:
        return ready
    got = {d for d in client.download_objects_batch(wanted) if d in wanted and wanted[d].is_file()}
    if limiter is not None:
        limiter.acquire(sum(pieces[d] for d in got))
    return ready | got

