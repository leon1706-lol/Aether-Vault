"""Random submit/cancel sequences never break the engine's limits, and every reader ends with data or an error."""
from __future__ import annotations

import pytest
import threading
import time
from concurrent.futures import CancelledError

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from av_driver.io.engine import Engine
from tests.driver.io.faultsource import FaultySource

pytestmark = pytest.mark.usefixtures("traced")

ops = st.lists(st.tuples(st.sampled_from(["submit", "cancel", "promote"]), st.integers(0, 5), st.integers(0, 3)), min_size=1, max_size=30)


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(ops=ops, workers=st.integers(1, 4), limit=st.integers(1000, 9000))
def test_limits_hold_and_every_reader_finishes(tmp_path_factory, ops, workers, limit):
    source = FaultySource(block=500)
    blobs = [bytes([k + 1]) * (1500 + 700 * k) for k in range(6)]
    digests = [source.add(b) for b in blobs]
    engine = Engine(source, tmp_path_factory.mktemp("c"), workers=workers, inflight_bytes=limit, sleep=lambda s: None)
    futures = []
    for op, index, cls in ops:
        digest, size = digests[index], len(blobs[index])
        if op == "submit":
            futures.append((index, engine.submit(digest, size, cls)))
        elif op == "cancel" and futures:
            engine.cancel(futures[index % len(futures)][1])
        else:
            engine.promote(digest, cls)
        snap = engine.snapshot()
        assert snap["running"] <= workers
        assert snap["inflight_bytes"] <= limit or snap["running"] == 1
    assert engine.drain(20)
    for index, future in futures:
        try:
            assert future.result(5).read_bytes() == blobs[index]
        except CancelledError:
            pass
    assert source.max_active <= workers
    snap = engine.snapshot()
    assert snap["running"] == 0 and snap["inflight_bytes"] == 0 and snap["queued"] == 0
    engine.close()


def test_a_new_request_waits_for_the_cancelled_transfer_to_let_go_of_the_file(tmp_path):
    """Cancelling every reader does not stop the worker at once; a second writer to the same `.part` must not start before it has."""
    entered, leave = threading.Event(), threading.Event()
    writers, most = [], []

    class Slow(FaultySource):
        def read(self, digest, start=0, end=None, cancel=None):
            writers.append(1)
            most.append(len(writers))
            try:
                entered.set()
                assert leave.wait(20)
                yield from super().read(digest, start, end, None)
            finally:
                writers.pop()

    source = Slow(block=500)
    data = b"q" * 4000
    digest = source.add(data)
    engine = Engine(source, tmp_path / "c", workers=4, inflight_bytes=1 << 20, sleep=lambda s: None)
    first = engine.submit(digest, len(data))
    assert entered.wait(20)
    engine.cancel(first)
    second = engine.submit(digest, len(data))
    time.sleep(0.3)  # the second job must still be queued
    assert engine.snapshot()["queued"] == 1 and engine.snapshot()["running"] == 1
    leave.set()
    assert second.result(20).read_bytes() == data and max(most) == 1
    engine.close()
