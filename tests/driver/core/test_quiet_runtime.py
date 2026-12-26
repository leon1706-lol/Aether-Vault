"""AV Driver in quiet mode: limits only go down and come back, and an unused runtime ends at once."""
from __future__ import annotations

import os
import sys
import threading
from types import SimpleNamespace

import pytest

from av_driver.cache.memory import MemoryCache
from av_driver.core import runtime
from av_driver.fs.manager import Mounted, MountManager


def mounted(prefetch: int, memory: MemoryCache | None, committer: object = None) -> Mounted:
    ahead = SimpleNamespace(budget=prefetch) if prefetch else None
    host = SimpleNamespace(readahead=ahead, service=SimpleNamespace(memory=memory))
    made = Mounted({"path": "p"}, host, None, SimpleNamespace(close=None), None, None)
    made.committer = committer
    return made


def test_quiet_drops_read_ahead_and_memory_and_gives_them_back():
    manager = MountManager(SimpleNamespace(), wait=1)
    memory = MemoryCache(1000)
    memory.put("a", b"x")
    writer = SimpleNamespace(paused=False)
    one, bare = mounted(500, memory, writer), mounted(0, None)
    manager._mounted = {"1": one, "2": bare}
    manager.set_quiet(True)
    manager.set_quiet(True)  # saying it twice keeps the normal values
    assert one.host.readahead.budget == 0 and memory.budget == 0 and memory.get("a") is None and writer.paused
    manager.set_quiet(False)
    manager.set_quiet(False)
    assert one.host.readahead.budget == 500 and memory.budget == 1000 and not writer.paused and one.normal is None


def test_the_runtime_follows_quiet_mode(monkeypatch):
    monkeypatch.setenv("AV_QUIET", "on")
    lowered: list = []
    monkeypatch.setattr(runtime, "low_priority", lowered.append)
    made = runtime.Runtime()
    made.check_quiet(100)
    assert made.quiet and made.manager.quiet and lowered == [True]
    monkeypatch.setenv("AV_QUIET", "off")
    made.check_quiet(105)  # looked up every ten seconds only
    assert made.quiet
    assert made.unused(made.last_activity + 6, False) and not made.unused(made.last_activity + 4, False)
    assert not made.unused(made.last_activity + 6, True)
    made.self_repair(10**9)
    assert made.repairing is None
    made.check_quiet(111)
    assert not made.quiet and lowered == [True, False]
    assert not made.unused(made.last_activity + 6, False)


def test_a_host_without_read_ahead_or_memory_is_left_alone():
    manager = MountManager(SimpleNamespace(), wait=1)
    manager._mounted = {"1": Mounted({"path": "p"}, SimpleNamespace(), None, SimpleNamespace(close=None), None, None)}
    manager.set_quiet(True)
    manager.set_quiet(False)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the Linux way of lowering priority")
def test_linux_priority_goes_down_and_comes_back():
    ended = threading.Thread(target=lambda: None)
    ended.start()
    ended.join()
    try:
        runtime.low_priority(True)
        assert os.sched_getscheduler(0) == os.SCHED_BATCH
    finally:
        runtime.low_priority(False)
    assert os.sched_getscheduler(0) == os.SCHED_OTHER
    asked = []
    runtime._linux_priority(True, [ended.native_id], lambda *a: asked.append(a), 251)  # a thread that is gone
    runtime._linux_priority(True, [], lambda *a: asked.append(a), None)
    assert asked == [(251, 1, ended.native_id, runtime.IOPRIO_IDLE)]
