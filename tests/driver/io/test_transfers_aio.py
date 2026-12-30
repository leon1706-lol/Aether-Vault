"""Batch downloads, parallel uploads and the asyncio facade."""
from __future__ import annotations

import asyncio

import pytest

from av_driver.aio import AsyncEngine
from av_driver.io.engine import Engine
from av_driver.io.limiter import Limiter
from av_driver.io.transfers import fetch_batch
from tests.driver.io.faultsource import FaultySource, digest_of

pytestmark = pytest.mark.usefixtures("traced")


class FakeClient:
    """Stores the bytes it is given, like the registry client does after verifying each frame."""

    def __init__(self, data, skip=()):
        self.data, self.skip, self.calls = data, set(skip), []

    def download_objects_batch(self, items):
        self.calls.append(sorted(items))
        done = set()
        for digest, dest in items.items():
            if digest in self.data and digest not in self.skip:
                dest.write_bytes(self.data[digest])
                done.add(digest)
        done.add("ffff")  # something nobody asked for must be ignored
        return done


def test_a_batch_fetches_what_is_missing_and_reports_the_rest(tmp_path):
    blobs = {digest_of(bytes([i]) * 10): bytes([i]) * 10 for i in range(5)}
    present = next(iter(blobs))
    (tmp_path / present).write_bytes(blobs[present])
    client = FakeClient(blobs, skip=[list(blobs)[1]])
    sizes = {d: 10 for d in blobs}
    ready = fetch_batch(client, sizes, tmp_path)
    assert ready == set(blobs) - {list(blobs)[1]} and "ffff" not in ready
    assert present not in client.calls[0]
    assert fetch_batch(client, {present: 10}, tmp_path) == {present} and len(client.calls) == 1  # nothing to ask for


def test_batch_bytes_count_against_the_rate_limit(tmp_path):
    blobs = {digest_of(b"x" * 100): b"x" * 100}
    now = [0.0]
    limiter = Limiter(1000, burst=100, clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s))
    fetch_batch(FakeClient(blobs), {d: 100 for d in blobs}, tmp_path, limiter)
    fetch_batch(FakeClient({}), {"a" * 64: 100}, tmp_path, limiter)  # nothing arrived, nothing is charged
    assert now[0] == 0.0
    limiter.acquire(100)
    assert now[0] > 0


def test_the_async_engine_fetches_one_and_many(tmp_path):
    source = FaultySource()
    blobs = [bytes([k]) * 3000 for k in range(1, 4)]
    digests = [source.add(b) for b in blobs]
    engine = Engine(source, tmp_path / "c")

    async def go():
        aio = AsyncEngine(engine)
        one = await aio.fetch(digests[0], 3000)
        many = await aio.fetch_all({d: 3000 for d in digests})
        return one, many

    one, many = asyncio.run(go())
    assert one.read_bytes() == blobs[0] and [many[d].read_bytes() for d in digests] == blobs
    engine.close()


def test_cancelling_the_awaiting_task_cancels_only_its_own_reader(tmp_path):
    source = FaultySource()
    digest = source.add(b"z" * 20000)
    gate = source.hold(digest)
    engine = Engine(source, tmp_path / "c")
    other = engine.submit(digest, 20000)

    async def go():
        aio = AsyncEngine(engine)
        task = asyncio.ensure_future(aio.fetch(digest, 20000))
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(go())
    gate.set()
    assert other.result(5).read_bytes() == b"z" * 20000
    engine.close()
