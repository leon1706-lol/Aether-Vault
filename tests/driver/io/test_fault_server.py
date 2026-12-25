"""The real registry client and the transfer engine against faults on the wire (WP4's gate)."""
from __future__ import annotations

import hashlib
import os
import time

import pytest

from av_driver.io.engine import Engine
from av_sdk import storage
from tests.driver.io.faultserver import FaultServer

DATA = os.urandom(3 << 20)  # several blocks, so a cut answer leaves something to go on from
DIGEST = hashlib.sha256(DATA).hexdigest()


@pytest.fixture
def repo(tmp_path):
    objects = tmp_path / "repo" / ".av" / "objects" / DIGEST[:2]
    objects.mkdir(parents=True)
    (objects / DIGEST[2:]).write_bytes(DATA)
    return tmp_path / "repo"


@pytest.fixture
def server(repo):
    server = FaultServer(repo)
    yield server
    server.stop()


@pytest.fixture
def engine(tmp_path, server):
    with storage.open_remote(server.url, "demo") as remote:
        remote.client._timeout = (5, 1)
        engine = Engine(remote.objects, tmp_path / "cache", sleep=lambda s: None, jitter=lambda ceiling: 0)
        yield engine
        engine.close()


def got(engine) -> bytes:
    return engine.submit(DIGEST, len(DATA)).result(30).read_bytes()


@pytest.mark.parametrize("fault", ["reset", "truncate", "stall", "short", 429, 503])
def test_a_fault_on_the_wire_ends_in_the_right_bytes(server, engine, fault):
    server.script[DIGEST] = [fault]
    assert got(engine) == DATA
    assert engine.snapshot()["finished"] == 1 and engine.snapshot()["failed"] == 0


def test_a_cut_download_goes_on_where_it_stopped(server, engine):
    server.script[DIGEST] = ["truncate"]
    assert got(engine) == DATA
    ranges = [r for method, path, r in server.requests if method == "GET" and DIGEST in path]
    assert len(ranges) == 2 and ranges[1].startswith("bytes=") and ranges[1] != "bytes=0-"


def test_a_token_refused_in_the_middle_is_not_retried_and_nothing_is_published(server, engine, tmp_path):
    server.script[DIGEST] = ["truncate", 401]
    with pytest.raises(storage.StorageError) as caught:
        got(engine)
    assert caught.value.reason == "auth_failed" and server.count("GET", DIGEST) == 2
    assert not (tmp_path / "cache" / DIGEST).exists()
    assert got(engine) == DATA  # with the token accepted again


def test_a_restarted_server_is_found_again(repo, server, engine):
    assert got(engine) == DATA
    port = server.server.server_address[1]
    server.stop()
    (engine.dest_dir / DIGEST).unlink()
    with pytest.raises(storage.StorageError) as caught:
        got(engine)
    assert caught.value.reason == "unavailable_offline"
    again = FaultServer(repo, port=port)
    try:
        assert got(engine) == DATA
    finally:
        again.stop()


def test_a_narrow_line_and_our_own_limit_both_slow_it_down(server, tmp_path):
    server.bytes_per_second = 8 << 20
    with storage.open_remote(server.url, "demo") as remote:
        engine = Engine(remote.objects, tmp_path / "slow", bytes_per_second=16 << 20)
        started = time.monotonic()
        assert engine.submit(DIGEST, len(DATA)).result(30).read_bytes() == DATA
        assert time.monotonic() - started >= 0.3  # 3 MiB at 8 MiB/s
        engine.close()
