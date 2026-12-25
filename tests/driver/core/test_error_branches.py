"""Failure branches no ordinary run reaches."""
from __future__ import annotations

import hashlib
import os
import sys
import threading
import types

import pytest

from av_driver.cache.service import ObjectService
from av_driver.cache.store import Cache
from av_driver.core import runtime, state, transport
from av_driver.fabric import client as fabric
from av_driver.io.engine import Engine
from tests.driver.io.faultsource import FaultySource


@pytest.fixture
def service(tmp_path):
    cache = Cache(tmp_path / "cache", budget_bytes=1 << 20)
    engine = Engine(FaultySource(), cache.partial_dir())
    yield ObjectService(cache, engine, "a")
    engine.close()
    cache.close()


def test_closing_leaves_a_temporary_file_that_cannot_be_removed(service, tmp_path):
    (tmp_path / "held").mkdir()  # unlink refuses a folder as Windows refuses an open file
    service._oversize["x"] = tmp_path / "held"
    service.close()
    assert (tmp_path / "held").is_dir()


def test_a_batch_every_piece_of_which_was_taken_elsewhere_asks_for_nothing(service):
    service._batches({"a" * 64: 1}, {}, 0)  # nothing is waiting, so a request would fail here


def test_a_thread_the_system_will_not_reschedule_is_left_as_it_is(monkeypatch):
    def refuse(*_):
        raise OSError("forbidden")

    for name, value in (("SCHED_BATCH", 3), ("SCHED_OTHER", 0), ("sched_param", lambda _: None), ("sched_setscheduler", refuse)):
        monkeypatch.setattr(os, name, value, raising=False)
    calls = []
    runtime._linux_priority(True, [1], lambda *a: calls.append(a), 251)
    assert len(calls) == 1


def test_enabling_after_an_uninstall_installs_again(driver_home):
    state.uninstall()
    assert state.load()["phase"] == "not_installed"
    assert state.enable()["phase"] == "active"


@pytest.mark.skipif(sys.platform != "win32", reason="named pipes")
def test_a_caller_that_leaves_before_it_is_taken_does_not_end_the_server(tmp_path):
    served = threading.Event()
    listener = transport.Listener(tmp_path, lambda stream: served.set())
    open(listener.address, "r+b", buffering=0).close()  # gone before anyone waits for it
    thread = threading.Thread(target=listener.serve_forever, daemon=True)
    thread.start()
    try:
        for _ in range(100):
            try:
                open(listener.address, "r+b", buffering=0).close()
            except OSError:
                pass
            if served.wait(0.1):
                break
        assert served.is_set()
    finally:
        listener.shutdown()
        listener.server_close()
        thread.join(10)


def test_a_node_that_is_an_objects_home_reads_its_own_copy(driver_home):
    data = b"kept here"
    digest = hashlib.sha256(data).hexdigest()
    path = driver_home / "cache" / "objects" / digest[:2] / digest[2:]
    path.parent.mkdir(parents=True)
    path.write_bytes(data)
    registry = types.SimpleNamespace(capabilities=lambda: types.SimpleNamespace(local=False), has=lambda _: False)
    reader = fabric.Shared(registry, "p", "c" * 64, types.SimpleNamespace())
    assert b"".join(reader.read(digest, 0, 4)) == b"kept"
