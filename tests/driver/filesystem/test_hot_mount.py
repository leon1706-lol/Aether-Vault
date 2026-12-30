"""A layered file that is read in full again and again is served from one verified copy, when the settings say so."""
from __future__ import annotations

import hashlib
import json
import random
import time

from av_driver.core import config
from av_driver.fs.manager import MountManager

from .test_conformance import safetensors
from .test_manager import FakeAdapter, commit_all, home, repo, spec  # noqa: F401


def model(repo):  # noqa: F811
    rng = random.Random(3)
    data = safetensors({f"layer{n}": rng.randbytes(300_000 + n) for n in range(5)})
    (repo / "model.safetensors").write_bytes(data)
    stored = repo / ".av" / "config"
    stored.write_text(json.dumps({**json.loads(stored.read_text(encoding="utf-8")), "lfs_threshold_mb": 1}), encoding="utf-8")
    commit_all(repo, "model", "model.safetensors")
    return data


def read_all(host, data) -> bytes:
    handle = host.open(host.lookup(1, "model.safetensors"))
    got = b"".join(host.read(handle, at, 65536) for at in range(0, len(data), 65536))
    host.release(handle)
    return got


def built(host, data):
    wanted = hashlib.sha256(data).hexdigest()
    for _ in range(500):
        if host._hot_copies.get(wanted) is not None:
            return host._hot_copies[wanted]
        time.sleep(0.01)
    return None


def test_the_second_full_read_makes_a_copy_and_later_reads_use_it(home, repo):  # noqa: F811
    data = model(repo)
    config.configure(sets={"cache.hot_copies": "true"})
    adapter = FakeAdapter()
    adapter.hold = 600  # the stand-in mount ends itself after 20 s, which a slow runner can pass here
    manager = MountManager(adapter, wait=5)
    record = manager.mount(spec(home, repo))
    host = adapter.hosts[record["path"]]
    assert host.hot is not None
    assert read_all(host, data) == data and built(host, b"") is None and not host._hot_copies
    assert read_all(host, data) == data
    copy = built(host, data)
    assert copy is not None and copy.read_bytes() == data
    handle = host.open(host.lookup(1, "model.safetensors"))
    assert host.read(handle, 700_000, 100) == data[700_000:700_100] and host.read(handle, len(data) - 3, 10) == data[-3:]
    copy.unlink()  # cleared away: the pieces still serve
    assert host.read(handle, 5, 100) == data[5:105]
    host.release(handle)
    manager.unmount("m")


def test_no_copies_unless_asked_and_none_for_a_strict_mount(home, repo):  # noqa: F811
    model(repo)
    adapter = FakeAdapter()
    manager = MountManager(adapter, wait=5)
    assert adapter.hosts[manager.mount(spec(home, repo, "a"))["path"]].hot is None
    config.configure(profile="performance")
    assert adapter.hosts[manager.mount(spec(home, repo, "b"))["path"]].hot is not None
    assert adapter.hosts[manager.mount(spec(home, repo, "c", guarantee="strict"))["path"]].hot is None
    for name in ("a", "b", "c"):
        manager.unmount(name)
