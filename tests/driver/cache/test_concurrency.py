"""The cache under many threads and under a killed process."""
from __future__ import annotations

import pytest
import os
import subprocess
import sys
import textwrap
import threading
from pathlib import Path

from av_driver.cache.store import Cache
from tests.driver.cache.test_store import make_file

pytestmark = pytest.mark.usefixtures("traced")


def test_threads_adopting_opening_and_evicting_never_serve_wrong_bytes(tmp_path):
    cache = Cache(tmp_path / "c", budget_bytes=6_000)
    blobs = {}
    for i in range(12):
        data = bytes([i]) * 1000
        path, digest = make_file(tmp_path, data, f"b{i}")
        blobs[digest] = (data, path)
    errors: list[str] = []
    stop = threading.Event()

    def writer(items):
        for digest, (data, path) in items:
            try:
                twin = path.with_name(path.name + ".w")
                twin.write_bytes(data)
                cache.adopt(twin, digest, "s")
            except Exception as exc:  # a full cache may refuse; nothing else may happen
                if "quota" not in str(exc) and "space" not in str(exc) and "full" not in str(exc):
                    errors.append(repr(exc))

    def reader():
        while not stop.is_set():
            for digest, (data, _p) in blobs.items():
                lease = cache.open("s", digest)
                if lease is not None:
                    with lease:
                        if lease.path.read_bytes() != data:
                            errors.append("wrong bytes served")

    def evictor():
        while not stop.is_set():
            cache.evict(2_000)

    items = list(blobs.items())
    threads = [threading.Thread(target=writer, args=(items[i::3],)) for i in range(3)]
    threads += [threading.Thread(target=reader) for _ in range(3)] + [threading.Thread(target=evictor)]
    for t in threads:
        t.start()
    for t in threads[:3]:
        t.join()
    stop.set()
    for t in threads[3:]:
        t.join()
    assert errors == []
    assert cache.verify_all()["damaged"] == []
    cache.close()


def test_a_killed_process_leaves_a_cache_that_still_works(tmp_path):
    root = tmp_path / "c"
    script = textwrap.dedent(f"""
        import os, sys, pathlib
        sys.path.insert(0, {str(Path(__file__).resolve().parents[3])!r})
        from av_driver.cache.store import Cache
        from tests.driver.cache.test_store import make_file
        cache = Cache(pathlib.Path({str(root)!r}), budget_bytes=1_000_000)
        i = 0
        while True:
            data = os.urandom(5000)
            path, digest = make_file(pathlib.Path({str(tmp_path)!r}), data, "k%d" % i)
            cache.adopt(path, digest, "s")
            if i == 5:
                print("ready", flush=True)
            i += 1
    """)
    proc = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, text=True, cwd=os.getcwd())
    try:
        assert proc.stdout.readline().strip() == "ready"
    finally:
        proc.kill()
        proc.wait()
    cache = Cache(root, budget_bytes=1_000_000)
    report = cache.verify_all()
    assert report["damaged"] == [] and report["checked"] >= 5
    data = b"after the crash" * 10
    path, digest = make_file(tmp_path, data, "after")
    cache.adopt(path, digest, "s")
    with cache.open("s", digest) as lease:
        assert lease.path.read_bytes() == data
    assert cache.rebuild_index() >= 6
    cache.close()
