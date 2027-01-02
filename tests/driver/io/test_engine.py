"""The transfer engine against a source that fails on demand."""
from __future__ import annotations

import time
from concurrent.futures import CancelledError

import pytest

from av_driver.errors import DriverError
from av_driver.io.engine import Engine, status_of
from av_driver.rules import admission, retry
from av_sdk.storage import StorageError
from tests.driver.io.faultsource import FaultySource

pytestmark = pytest.mark.usefixtures("traced")


@pytest.fixture
def source():
    return FaultySource()


@pytest.fixture
def make(tmp_path, source):
    engines = []

    def build(**kw):
        kw.setdefault("sleep", lambda s: None)
        kw.setdefault("jitter", lambda ceiling: ceiling)
        engine = Engine(source, tmp_path / "cache", **kw)
        engines.append(engine)
        return engine

    yield build
    for engine in engines:
        engine.close()


def blob(n=5000, seed=1):
    return bytes((i * seed) % 251 for i in range(n))


def test_a_piece_is_published_only_under_its_own_digest(make, source):
    digest = source.add(blob())
    engine = make()
    path = engine.submit(digest, 5000).result(5)
    assert path.name == digest and path.read_bytes() == blob()
    assert engine.drain(5) and engine.snapshot()["finished"] == 1 and engine.snapshot()["bytes"] == 5000
    assert engine.submit(digest, 5000).result(5) == path and len(source.reads) == 1  # already there: nothing is fetched


def test_many_readers_of_one_piece_share_one_transfer(make, source):
    digest = source.add(blob(20000))
    gate = source.hold(digest)
    engine = make()
    futures = [engine.submit(digest, 20000) for _ in range(10)]
    assert source.entered[digest].wait(5)
    gate.set()
    paths = {f.result(5) for f in futures}
    assert len(paths) == 1 and len(source.reads) == 1
    assert engine.snapshot()["joined"] == 9 and engine.snapshot()["started"] == 1


def test_a_transfer_stops_only_when_the_last_reader_leaves(make, source):
    digest = source.add(blob(20000))
    gate = source.hold(digest)
    engine = make()
    a, b = engine.submit(digest, 20000), engine.submit(digest, 20000)
    assert source.entered[digest].wait(5)
    engine.cancel(a)
    with pytest.raises(CancelledError):
        a.result(1)
    assert not b.done()
    gate.set()
    assert b.result(5).read_bytes() == blob(20000)

    other = source.add(blob(20000, 3))
    gate2 = source.hold(other)
    c = engine.submit(other, 20000)
    assert source.entered[other].wait(5)
    engine.cancel(c)
    engine.cancel(c)  # a second cancel is harmless
    assert engine.drain(5) and not (engine.dest_dir / other).exists()
    with pytest.raises(CancelledError):
        c.result(1)
    gate2.set()
    fresh = engine.submit(other, 20000)  # the cancelled digest can be requested again
    assert fresh.result(5).read_bytes() == blob(20000, 3)


def test_a_queued_transfer_that_loses_its_last_reader_never_starts(make, source):
    first, second = source.add(blob(1000, 1)), source.add(blob(1000, 2))
    gate = source.hold(first)
    engine = make(workers=1)
    f1 = engine.submit(first, 1000)
    assert source.entered[first].wait(5)
    f2 = engine.submit(second, 1000)
    engine.cancel(f2)
    gate.set()
    f1.result(5)
    assert engine.drain(5) and second not in source.started


def test_foreground_goes_before_background_and_promote_moves_a_piece_up(make, source):
    blocker = source.add(blob(1000, 9))
    gate = source.hold(blocker)
    order = [source.add(blob(1000, k)) for k in (2, 3, 4)]
    engine = make(workers=1)
    engine.submit(blocker, 1000)
    assert source.entered[blocker].wait(5)
    futures = [engine.submit(order[0], 1000, admission.BACKGROUND), engine.submit(order[1], 1000, admission.READAHEAD),
               engine.submit(order[2], 1000, admission.BACKGROUND)]
    engine.promote(order[2], admission.FOREGROUND)
    engine.promote("not a job", admission.FOREGROUND)
    gate.set()
    for f in futures:
        f.result(5)
    assert source.started[1:] == [order[2], order[1], order[0]]
    engine.submit(order[0], 1000, admission.BACKGROUND).result(5)


def test_workers_and_inflight_bytes_are_never_exceeded(make, source):
    digests = [source.add(blob(3000, k)) for k in range(1, 9)]
    engine = make(workers=3, inflight_bytes=7000)
    futures = [engine.submit(d, 3000) for d in digests]
    for f in futures:
        f.result(10)
    assert source.max_active <= 2  # 3 x 3000 would be 9000 bytes in flight, over the limit
    assert engine.snapshot()["inflight_bytes"] == 0 and engine.snapshot()["running"] == 0


def test_closing_drops_what_still_waits(make, source):
    digests = [source.add(blob(3000, k)) for k in range(1, 4)]
    source.hold(digests[0])
    engine = make(workers=1)
    futures = [engine.submit(d, 3000) for d in digests]
    assert source.entered[digests[0]].wait(10)
    engine.close()
    assert all(f.done() for f in futures) and source.started == [digests[0]]


def test_a_piece_larger_than_the_limit_still_runs_alone(make, source):
    digest = source.add(blob(9000))
    engine = make(workers=2, inflight_bytes=100)
    assert engine.submit(digest, 9000).result(5).read_bytes() == blob(9000)


def test_a_lost_connection_is_retried_with_growing_waits(tmp_path, source):
    waits = []
    engine = Engine(source, tmp_path / "c", sleep=waits.append, jitter=lambda ceiling: ceiling)
    digest = source.add(blob())
    source.script[digest] = [("fail", "unavailable_offline")] * 3
    assert engine.submit(digest, 5000).result(5).read_bytes() == blob()
    assert waits == [0.25, 0.5, 1.0] and engine.snapshot()["retries"] == 3
    engine.close()


def test_retrying_stops_after_the_scheduled_attempts(tmp_path, source):
    waits = []
    engine = Engine(source, tmp_path / "c", sleep=waits.append, jitter=lambda ceiling: ceiling)
    digest = source.add(blob())
    source.script[digest] = [("fail", "unavailable_offline")] * 10
    with pytest.raises(StorageError) as caught:
        engine.submit(digest, 5000).result(5)
    assert caught.value.reason == "unavailable_offline"
    assert len(waits) == len(retry.schedule(5, 250, 8000, 60000)) and len(source.reads) == len(waits) + 1
    engine.close()


@pytest.mark.parametrize("reason", ["auth_failed", "access_denied", "not_found", "disk_full", "validation"])
def test_what_waiting_cannot_fix_is_never_retried(make, source, reason):
    digest = source.add(blob())
    source.script[digest] = [("fail", reason)] * 5
    engine = make()
    with pytest.raises(StorageError):
        engine.submit(digest, 5000).result(5)
    assert len(source.reads) == 1 and engine.snapshot()["retries"] == 0 and engine.snapshot()["failed"] == 1


def test_bytes_with_the_wrong_hash_are_tried_once_more_then_refused(make, source):
    digest = source.add(blob())
    source.script[digest] = ["bad"]
    engine = make()
    assert engine.submit(digest, 5000).result(5).read_bytes() == blob()
    assert [s for _, s in source.reads] == [0, 0]

    other = source.add(blob(5000, 7))
    source.script[other] = ["bad", "bad"]
    with pytest.raises(StorageError) as caught:
        engine.submit(other, 5000).result(5)
    assert caught.value.reason == "hash_mismatch" and caught.value.code == "integrity_failed"
    assert not (engine.dest_dir / other).exists() and not (engine.dest_dir / (other + ".part")).exists()


def test_a_cut_download_resumes_from_what_arrived(make, source):
    digest = source.add(blob(9000))
    source.script[digest] = [("cut", 4000, "unavailable_offline")]
    engine = make()
    assert engine.submit(digest, 9000).result(5).read_bytes() == blob(9000)
    assert [s for _, s in source.reads] == [0, 4000] and engine.snapshot()["resumed_bytes"] == 4000


def test_without_range_support_a_cut_download_starts_over(tmp_path):
    source = FaultySource(ranges=False)
    digest = source.add(blob(9000))
    source.script[digest] = [("cut", 4000, "unavailable_offline")]
    engine = Engine(source, tmp_path / "c", sleep=lambda s: None, jitter=lambda c: c)
    assert engine.submit(digest, 9000).result(5).read_bytes() == blob(9000)
    assert [s for _, s in source.reads] == [0, 0]
    engine.close()


def test_the_rate_limit_slows_a_transfer_down(tmp_path, source):
    now = [0.0]
    slept = []

    def sleep(seconds):
        slept.append(seconds)
        now[0] += seconds

    engine = Engine(source, tmp_path / "c", bytes_per_second=10_000, clock=lambda: now[0], sleep=sleep)
    digest = source.add(blob(200_000))
    engine.submit(digest, 200_000).result(10)
    assert now[0] >= 200_000 / 10_000 - 7  # the first 65 KB burst is free; the rest takes time
    assert sum(slept) > 5
    engine.close()


def test_a_cancelled_transfer_does_not_wait_for_the_rate_limit(tmp_path, source):
    engine = Engine(source, tmp_path / "c", bytes_per_second=1000, sleep=lambda s: time.sleep(0.001))
    digest = source.add(blob(300_000))
    future = engine.submit(digest, 300_000)
    time.sleep(0.05)
    engine.cancel(future)
    assert engine.drain(5)
    engine.close()


def test_closing_cancels_waiting_readers_and_refuses_new_ones(make, source):
    digest = source.add(blob(20000))
    source.hold(digest)
    engine = make()
    future = engine.submit(digest, 20000)
    assert source.entered[digest].wait(5)
    engine.close()
    with pytest.raises(CancelledError):
        future.result(2)
    with pytest.raises(DriverError):
        engine.submit(digest, 20000)


def test_drain_times_out_while_work_is_held(make, source):
    digest = source.add(blob(20000))
    gate = source.hold(digest)
    engine = make()
    engine.submit(digest, 20000)
    assert source.entered[digest].wait(5)
    assert engine.drain(0.05) is False
    gate.set()
    assert engine.drain(5) is True


def test_status_of_judges_errors_for_the_retry_rule():
    assert status_of(StorageError("validation", "x", "unavailable_offline")) == 0
    assert status_of(StorageError("validation", "x", "remote_error")) == 0
    assert status_of(StorageError("validation", "x", "rate_limited")) == 429
    assert status_of(StorageError("auth_failed", "x", "auth_failed")) == 403
    assert status_of(ConnectionResetError("x")) == 0
    assert status_of(OSError(28, "disk full")) == 403
    assert retry.retryable(status_of(TimeoutError()))


def test_a_disk_error_while_writing_is_not_retried(make, source, monkeypatch):
    digest = source.add(blob())
    engine = make()
    import av_driver.io.engine as mod

    def full(*a, **k):
        raise OSError(28, "no space")

    monkeypatch.setattr(mod.os, "fsync", full)
    with pytest.raises(OSError):
        engine.submit(digest, 5000).result(5)
    assert len(source.reads) == 1


def test_an_oserror_that_may_pass_is_retried(make, source, monkeypatch):
    digest = source.add(blob())
    engine = make()
    import av_driver.io.engine as mod

    real, calls = mod.os.fsync, []

    def flaky(fd):
        calls.append(1)
        if len(calls) == 1:
            raise ConnectionResetError("x")
        return real(fd)

    monkeypatch.setattr(mod.os, "fsync", flaky)
    assert engine.submit(digest, 5000).result(5).read_bytes() == blob()
    assert engine.snapshot()["retries"] == 1


def test_cancelling_during_a_retry_wait_ends_the_transfer(tmp_path, source):
    digest = source.add(blob())
    source.script[digest] = [("fail", "unavailable_offline")] * 5
    holder = {}

    def sleep(seconds):
        holder["engine"].cancel(holder["future"])

    engine = Engine(source, tmp_path / "c", sleep=sleep, jitter=lambda c: c)
    holder["engine"] = engine
    holder["future"] = engine.submit(digest, 5000)
    with pytest.raises(CancelledError):
        holder["future"].result(5)
    assert engine.drain(5)
    engine.close()


def test_a_future_cancelled_by_its_owner_is_skipped_not_fatal(make, source):
    digest = source.add(blob(20000))
    gate = source.hold(digest)
    engine = make()
    mine, theirs = engine.submit(digest, 20000), engine.submit(digest, 20000)
    assert source.entered[digest].wait(5)
    assert mine.cancel()
    gate.set()
    assert theirs.result(5).read_bytes() == blob(20000) and mine.cancelled()

    other = source.add(blob(20000, 5))
    source.hold(other)
    waiting = engine.submit(other, 20000)
    assert source.entered[other].wait(5)
    assert waiting.cancel()
    engine.close()  # must not raise on the already cancelled future


def test_a_registry_that_names_a_wait_is_left_alone_that_long(tmp_path, source):
    """Never longer than our own cap, and never shorter than our own schedule."""
    waits = []
    engine = Engine(source, tmp_path / "c", sleep=waits.append, jitter=lambda ceiling: ceiling)
    digest = source.add(blob())
    asked = []
    for seconds in (3, 600, 0.01):
        refused = StorageError("validation", "busy", "unavailable_offline")
        refused.retry_after = seconds
        asked.append(refused)
    plain = source.read

    def read(*args, **kwargs):
        if asked:
            raise asked.pop(0)
        return plain(*args, **kwargs)

    source.read = read
    assert engine.submit(digest, 5000).result(5).read_bytes() == blob()
    assert waits == [3, 8, 1]
    engine.close()


@pytest.mark.parametrize("header,seconds", [("7", 7.0), ("Wed, 21 Oct 2026 07:28:00 GMT", 0.0), (None, 0.0)])
def test_the_wait_a_registry_asks_for_travels_with_the_error(header, seconds, monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from av_engine.client import VaultClient
    from av_sdk import storage

    answer = SimpleNamespace(status_code=429, headers={} if header is None else {"Retry-After": header})
    client = VaultClient("http://127.0.0.1:9")
    monkeypatch.setattr(client.session, "get", lambda *a, **k: nullcontext(answer))
    monkeypatch.setattr(client, "_raise_for_auth", lambda resp: None)
    remote = storage.RemoteObjects.__new__(storage.RemoteObjects)
    remote.client = client
    with pytest.raises(StorageError) as caught:
        list(remote.read("a" * 64))
    assert caught.value.retry_after == seconds
