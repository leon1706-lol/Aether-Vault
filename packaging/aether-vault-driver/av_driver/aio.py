"""asyncio faces: the transfer engine awaited instead of blocked on, and `aio.Driver`, the object API with every call run in
a worker thread so the event loop goes on."""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Any

from av_driver import public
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


class _Threaded:
    """Every method of `target` as a coroutine."""

    def __init__(self, target: Any) -> None:
        self._target = target

    def __getattr__(self, name: str) -> Callable[..., Any]:
        method = getattr(self._target, name)
        if name.startswith("_") or not callable(method):
            raise AttributeError(name)

        async def call(*args: Any, **kwargs: Any) -> Any:
            return await asyncio.to_thread(method, *args, **kwargs)

        return call


class Driver(_Threaded):
    """`async with aio.Driver.open() as driver: path = await driver.fs.mount(Mount(...))`"""

    def __init__(self, inner: public.Driver | None = None) -> None:
        super().__init__(inner or public.Driver())
        self.fs, self.cache, self.workloads = (_Threaded(x) for x in (self._target.fs, self._target.cache, self._target.workloads))

    @classmethod
    def open(cls) -> Driver:
        return cls()

    async def __aenter__(self) -> Driver:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await asyncio.to_thread(self._target.close)
