"""An asyncio face for the transfer engine: the same engine, awaited instead of blocked on."""
from __future__ import annotations

import asyncio
from pathlib import Path

from av_driver.io.engine import Engine
from av_driver.rules import admission


class AsyncEngine:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    async def fetch(self, digest: str, size: int, cls: int = admission.FOREGROUND) -> Path:
        """The verified file of `digest`. Cancelling the awaiting task cancels this reader, not other readers' transfer."""
        future = self.engine.submit(digest, size, cls)
        try:
            return await asyncio.wrap_future(future)
        except asyncio.CancelledError:
            self.engine.cancel(future)
            raise

    async def fetch_all(self, pieces: dict[str, int], cls: int = admission.FOREGROUND) -> dict[str, Path]:
        results = await asyncio.gather(*(self.fetch(d, s, cls) for d, s in pieces.items()))
        return dict(zip(pieces, results))
