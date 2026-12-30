"""The process ends without warning while a piece is downloaded, stored, indexed or dropped: the next start serves only
verified bytes and leaves nothing behind."""
from __future__ import annotations

import pytest

from tests.driver.killing import Killed

STORE = """
import hashlib, sys
from pathlib import Path
from av_driver.cache.store import Cache
from av_driver.core.runtime import pid_alive

work, verb = Path(sys.argv[1]), sys.argv[2]
cache = Cache(work / "cache", budget_bytes=1 << 20)
data = b"payload " * 500
digest = hashlib.sha256(data).hexdigest()

def store():
    (work / "src").write_bytes(data)
    cache.adopt(work / "src", digest, "me")

if verb == "write":
    store()
    print("stored", flush=True)
    cache.evict(0)
else:
    cache.sweep(pid_alive, min_age=0)
    stray = [p.name for p in (cache.root / "objects").glob("*/*") if p.parent.name + p.name != digest]
    assert not stray, stray
    lease = cache.open("me", digest)
    if lease is None:
        store()
    else:
        lease.close()
    with cache.reading("me", digest) as path:
        assert path.read_bytes() == data
    report = cache.verify_all()
    assert not report["damaged"] and not report["missing"], report
print("done", flush=True)
cache.close()
"""

DOWNLOAD = """
import sys
from pathlib import Path
from av_driver.cache.store import Cache
from av_driver.io.engine import PARALLEL_BYTES, Engine
from tests.driver.io.faultsource import FaultySource

work, large, verb = Path(sys.argv[1]), sys.argv[2] == "large", sys.argv[3]
size = PARALLEL_BYTES + 12345 if large else 40_000
data = bytes(range(256)) * (size // 256) + b"end"
source = FaultySource(block=1 << 20 if large else 1000)
digest = source.add(data)
cache = Cache(work / "cache", budget_bytes=1 << 30)
engine = Engine(source, cache.partial_dir(), workers=4 if large else 1, inflight_bytes=1 << 28)
path = engine.submit(digest, len(data)).result(timeout=120)
assert path.read_bytes() == data
cache.adopt(path, digest, "me", move=True)
assert not list(cache.partial_dir().iterdir()), list(cache.partial_dir().iterdir())
with cache.reading("me", digest) as held:
    assert held.read_bytes() == data
print("done", flush=True)
engine.close()
cache.close()
"""


@pytest.mark.parametrize("name", ["cache.before-publish", "cache.after-publish", "cache.before-index", "cache.mid-evict"])
def test_killed_while_storing_or_dropping(tmp_path, name):
    program = Killed(STORE, tmp_path, tmp_path)
    program.kill_then_finish(name)
    assert program.checked() == []


@pytest.mark.parametrize("size", ["small", "large"])
@pytest.mark.parametrize("name", ["io.mid-download", "io.before-verify", "io.after-verify"])
def test_killed_while_downloading(tmp_path, name, size):
    program = Killed(DOWNLOAD, tmp_path, tmp_path, size)
    program.kill_then_finish(name)
    assert program.checked() == []
