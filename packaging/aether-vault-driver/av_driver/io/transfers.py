"""Moving many small pieces at once: batch downloads and parallel uploads."""
from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from av_driver.io.limiter import Limiter
from av_driver.rules import retry

SMALL_PIECE = 1 << 20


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


def upload_all(put: Callable[[str, Path], Any], items: Sequence[tuple[str, Path]], *, workers: int = 4,
               sleep: Callable[[float], None] = time.sleep, limiter: Limiter | None = None,
               cancelled: Callable[[], bool] | None = None) -> dict[str, BaseException | None]:
    """Uploads (digest, path) items in parallel. Each is retried on failure with the same schedule as downloads, so one
    stumble does not fail a push. Returns digest -> None on success or the last error; nothing here raises."""
    waits = retry.schedule(5, 250, 8000, 60000)
    results: dict[str, BaseException | None] = {}
    lock = threading.Lock()

    def one(item: tuple[str, Path]) -> None:
        digest, path = item
        error: BaseException | None = None
        for attempt in range(len(waits) + 1):
            if cancelled is not None and cancelled():
                error = RuntimeError("cancelled")
                break
            try:
                if limiter is not None:
                    limiter.acquire(path.stat().st_size)
                put(digest, path)
                error = None
                break
            except Exception as exc:
                error = exc
                if attempt < len(waits):
                    sleep(waits[attempt] / 1000)
        with lock:
            results[digest] = error

    with ThreadPoolExecutor(max_workers=max(1, workers), thread_name_prefix="av-driver-up") as pool:
        list(pool.map(one, items))
    return results
