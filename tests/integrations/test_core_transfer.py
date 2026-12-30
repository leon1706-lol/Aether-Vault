import hashlib
import io

import pytest

from av_integrations.core import transfer
from av_integrations.core.transfer import DiskFull, Job, Throttle, fetch, fetch_all
from av_plugin_sdk.errors import Cancelled, Damaged, PluginError

DATA = bytes(range(256)) * 10_000
SHA = hashlib.sha256(DATA).hexdigest()


def reader(data=DATA, offsets=None):
    def open_at(offset):
        if offsets is not None:
            offsets.append(offset)
        return io.BytesIO(data[offset:])

    return open_at


def test_a_file_arrives_checked_and_nothing_partial_is_left(tmp_path):
    seen = []
    done = fetch(Job(tmp_path / "d" / "f", reader(), len(DATA), {"sha256": SHA.upper(), "crc": "x"}),
                 progress=seen.append, reserve=0)
    assert done.sha256 == SHA and done.checked and done.size == len(DATA) == sum(seen)
    assert [p.name for p in (tmp_path / "d").iterdir()] == ["f"]
    unchecked = fetch(Job(tmp_path / "g", reader()), reserve=0)
    assert not unchecked.checked and unchecked.sha256 == SHA


def test_a_broken_download_continues_where_it_stopped(tmp_path):
    with pytest.raises(Damaged, match="continues from there"):
        fetch(Job(tmp_path / "f", reader(DATA[:1000]), len(DATA)), reserve=0)
    offsets = []
    done = fetch(Job(tmp_path / "f", reader(offsets=offsets), len(DATA), {"sha256": SHA}), reserve=0)
    assert offsets == [1000] and done.sha256 == SHA
    (tmp_path / "g.part").write_bytes(DATA)
    offsets = []
    fetch(Job(tmp_path / "g", reader(offsets=offsets), len(DATA)), reserve=0)
    assert offsets == []


def test_wrong_bytes_are_thrown_away(tmp_path):
    with pytest.raises(Damaged, match="does not match"):
        fetch(Job(tmp_path / "f", reader(), len(DATA), {"md5": "0" * 32}), reserve=0)
    with pytest.raises(Damaged, match="longer"):
        fetch(Job(tmp_path / "g", reader(), 5), reserve=0)
    assert not (tmp_path / "f").exists() and not (tmp_path / "f.part").exists()


def test_a_full_disk_and_a_cancel_stop_before_more_is_written(tmp_path):
    with pytest.raises(DiskFull):
        fetch(Job(tmp_path / "f", reader(), 10), reserve=10**18)
    with pytest.raises(DiskFull):
        fetch(Job(tmp_path / "g", reader()), reserve=10**18)
    with pytest.raises(Cancelled):
        fetch(Job(tmp_path / "h", reader(), len(DATA)), cancelled=lambda: True, reserve=0)


def test_the_rate_is_held():
    now, slept = [0.0], []
    throttle = Throttle(100, clock=lambda: now[0], sleep=slept.append)
    throttle.take(100)
    throttle.take(100)
    now[0] = 10.0
    throttle.take(50)
    assert slept == [1.0]
    Throttle().take(10**9)


def test_one_bad_file_does_not_stop_the_others(tmp_path):
    def broken(offset):
        raise ConnectionError("reset")

    taken = []

    def jobs():
        for number in range(12):
            taken.append(number)
            yield Job(tmp_path / str(number), broken if number == 3 else reader(b"x"), 1,
                      {"sha256": "0" * 64} if number == 5 else {})

    results = fetch_all(jobs(), workers=2, reserve=0, throttle=Throttle(0))
    first = next(results)
    assert len(taken) <= 5  # bounded: the list is not read ahead
    every = [first, *results]
    failed = sorted(int(done.job.target.name) for done in every if done.error)
    assert failed == [3, 5] and len(every) == 12


def test_a_cancel_ends_every_worker(tmp_path):
    with pytest.raises(Cancelled):
        list(fetch_all([Job(tmp_path / str(n), reader(), len(DATA)) for n in range(8)], workers=2,
                       cancelled=lambda: True, reserve=0))
    assert transfer.RESERVE > 0


def test_a_git_blob_id_is_checked_while_the_file_arrives(tmp_path):
    content = b"known to git by header and content"
    for name in ("sha1", "sha256"):
        blob = hashlib.new(name, b"blob %d\0" % len(content) + content).hexdigest()
        job = transfer.Job(tmp_path / name, lambda offset: io.BytesIO(content[offset:]), len(content), {"git-blob": blob})
        assert transfer.fetch(job).checked and (tmp_path / name).read_bytes() == content
    wrong = transfer.Job(tmp_path / "wrong", lambda offset: io.BytesIO(content), len(content), {"git-blob": "0" * 40})
    with pytest.raises(Damaged):
        transfer.fetch(wrong)


def test_a_large_file_with_a_stated_sha256_goes_through_the_driver_engine(tmp_path, monkeypatch):
    pytest.importorskip("av_driver")
    data = bytes(range(256)) * 4096
    sha = hashlib.sha256(data).hexdigest()
    monkeypatch.setattr(transfer, "BY_DRIVER", 1)
    monkeypatch.setattr(transfer, "driver_on", lambda: True)
    seen: list[int] = []
    job = transfer.Job(tmp_path / "out.bin", lambda start: io.BytesIO(data[start:]), len(data), {"sha256": sha})
    done = transfer.fetch(job, progress=seen.append, reserve=0)
    assert done.checked and done.sha256 == sha and job.target.read_bytes() == data and seen == [len(data)]
    assert not (tmp_path / ".engine").exists()
    wrong = transfer.Job(tmp_path / "bad.bin", lambda start: io.BytesIO(data[start:]), len(data), {"sha256": "0" * 64})
    with pytest.raises(Damaged):
        transfer.fetch(wrong, reserve=0)
    assert not wrong.target.exists()
    with pytest.raises(Cancelled):
        slow = transfer.Job(tmp_path / "c.bin", lambda start: io.BytesIO(data[start:]), len(data), {"sha256": "1" * 64})
        transfer.fetch(slow, cancelled=lambda: True, reserve=0)


def test_whether_the_driver_is_on_is_read_from_its_state(monkeypatch):
    state = pytest.importorskip("av_driver.core.state")
    monkeypatch.setattr(state, "load", lambda: {"modules": ["core", "io"]})
    assert transfer.driver_on()
    monkeypatch.setattr(state, "load", lambda: {"modules": []})
    assert not transfer.driver_on()
    monkeypatch.setattr(transfer.importlib.util, "find_spec", lambda name: None)
    assert not transfer.driver_on()


def test_a_file_a_source_delivered_before_comes_from_the_driver_cache(tmp_path, monkeypatch):
    store = pytest.importorskip("av_driver.cache.store")
    state = pytest.importorskip("av_driver.core.state")
    data = bytes(range(256)) * 4096
    sha = hashlib.sha256(data).hexdigest()
    monkeypatch.setattr(transfer, "BY_DRIVER", 1)
    monkeypatch.setattr(transfer, "driver_on", lambda: True)
    monkeypatch.setattr(state, "load", lambda: {"modules": ["cache"]})
    from av_driver import api

    monkeypatch.setattr(api, "open_cache", lambda: store.Cache(tmp_path / "cache", budget_bytes=1 << 30))
    asked: list[int] = []

    def open_(start):
        asked.append(start)
        return io.BytesIO(data[start:])

    job = lambda name, scope: transfer.Job(tmp_path / name, open_, len(data), {"sha256": sha}, scope)  # noqa: E731
    transfer.fetch(job("one", "migration:a"), reserve=0)
    assert asked == [0]
    done = transfer.fetch(job("two", "migration:a"), reserve=0)
    assert asked == [0] and done.checked and (tmp_path / "two").read_bytes() == data
    transfer.fetch(job("three", "migration:b"), reserve=0)  # another source has no right to it
    assert asked == [0, 0]
    monkeypatch.setattr(state, "load", lambda: {"modules": []})
    transfer.fetch(job("four", "migration:a"), reserve=0)
    assert asked == [0, 0, 0]


def test_a_busy_processor_means_fewer_copies(monkeypatch):
    import os

    monkeypatch.delattr(os, "getloadavg", raising=False)
    assert transfer.spare_workers(6) == 6
    monkeypatch.setattr(os, "cpu_count", lambda: 8)
    for load, expected in ((0.2, 6), (5.0, 3), (40.0, 1)):
        monkeypatch.setattr(os, "getloadavg", lambda load=load: (load, 0, 0), raising=False)
        assert transfer.spare_workers(6) == expected


def test_an_error_of_the_driver_engine_names_the_file(tmp_path, monkeypatch):
    pytest.importorskip("av_driver")
    from concurrent.futures import Future

    from av_driver.io.engine import Engine
    from av_sdk.storage import StorageError

    def refused(self, digest, size):
        future: Future = Future()
        future.set_exception(StorageError("validation", "a range arrived incomplete", "remote_error"))
        return future

    monkeypatch.setattr(transfer, "BY_DRIVER", 1)
    monkeypatch.setattr(transfer, "driver_on", lambda: True)
    monkeypatch.setattr(Engine, "submit", refused)
    with pytest.raises(PluginError, match="x.bin: a range arrived incomplete"):
        transfer.fetch(Job(tmp_path / "x.bin", lambda start: io.BytesIO(), 10, {"sha256": "1" * 64}), reserve=0)
