"""Verified bytes onto the card: several readers fill page-locked buffers while earlier buffers are being copied, small
tensors share one buffer, large ones travel in pieces (rules and proofs: `DriverRing`, `DriverGpuBatch`)."""
from __future__ import annotations

from collections import deque
from collections.abc import Callable, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

from av_driver.accel import affinity
from av_driver.accel.backend import Session
from av_driver.errors import DriverError
from av_driver.rules import gpubatch, ring

CHUNK = 4 << 20  # measured on an RTX 5080: smaller buffers overlap reading and copying best
BUFFERS = 8
Fill = Callable[[memoryview, int], None]  # writes len(view) bytes of one tensor, starting at the given offset in it
Part = tuple[int, int, int, int]  # (tensor, offset in the tensor, offset in the buffer, length)


@dataclass(frozen=True)
class Source:
    size: int
    fill: Fill


def plan(sizes: Sequence[int], chunk: int) -> list[list[Part]]:
    """The buffers to fill, in order."""
    units: list[list[Part]] = []
    for batch in gpubatch.pack(sizes, chunk):
        index, offset, size = batch[0]
        if size > chunk:
            units += [[(index, at, 0, min(chunk, size - at))] for at in range(0, size, chunk)]
        else:
            units.append([(i, 0, place, length) for i, place, length in batch])
    return units


def run(session: Session, sources: Sequence[Source], addresses: Sequence[int], *, chunk: int = CHUNK, buffers: int = BUFFERS,
        streams: int = 4, verify: bool = False, cancelled: Callable[[], bool] = lambda: False) -> dict[str, int]:
    """Copies every source to its address. With `verify` each part is copied back and compared before it counts."""
    units = plan([s.size for s in sources], chunk)
    buffers = max(1, min(buffers, len(units) or 1))
    size = max((p[2] + p[3] for unit in units for p in unit), default=1)
    pinned: list[tuple[Any, memoryview]] = []
    state = ring.new(buffers)
    lanes = session.lanes(max(1, streams))
    filling: deque[tuple[int, int, Future[None]]] = deque()  # (unit, buffer, read)
    copying: deque[tuple[int, int, list[Any]]] = deque()  # (unit, buffer, events)
    stats = {"parts": 0, "bytes": 0, "buffers": buffers}

    def read(unit: list[Part], view: memoryview) -> None:
        for index, offset, place, length in unit:
            sources[index].fill(view[place:place + length], offset)

    def start_copy() -> None:
        number, buffer, future = filling.popleft()
        future.result()
        view = pinned[buffer][1]
        events = [session.copy_in(addresses[i] + offset, view[place:place + length], lanes[number % len(lanes)])
                  for i, offset, place, length in units[number]]
        copying.append((number, buffer, events))

    def finish_copy() -> None:
        nonlocal state
        number, buffer, events = copying.popleft()
        for event in events:
            session.wait(event)
        for index, offset, place, length in units[number]:
            if verify and session.copy_out(addresses[index] + offset, length) != bytes(pinned[buffer][1][place:place + length]):
                raise DriverError("integrity_failed", "the data on the graphics card differs from what was read")
            stats["parts"] += 1
            stats["bytes"] += length
        state = ring.complete(state, buffer)

    failed = True
    try:
        pinned.extend(session.pinned(size) for _ in range(buffers))
        with ThreadPoolExecutor(max_workers=buffers, initializer=affinity.near, initargs=(session.pci_bus(),)) as readers:
            for number, unit in enumerate(units):
                if cancelled():
                    raise DriverError("validation", "the load was cancelled")
                state, buffer = ring.submit(state, number)
                while buffer < 0:  # every buffer is busy: push one read on, or wait for the oldest copy
                    if filling and (not copying or filling[0][2].done()):
                        start_copy()
                    else:
                        finish_copy()
                    state, buffer = ring.submit(state, number)
                filling.append((number, buffer, readers.submit(read, unit, pinned[buffer][1])))
            while filling:
                start_copy()
            while copying:
                finish_copy()
        failed = False
    finally:
        try:
            session.sync()
            for handle, view in pinned:
                view.release()
                session.unpin(handle)
        except DriverError:
            if not failed:  # a card that already failed must not hide why
                raise
    return stats
