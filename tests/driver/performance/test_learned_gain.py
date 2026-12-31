"""What learned loading is worth: a job that reads its tensors in its own order over a slow registry, without and with
what two earlier runs taught, in turns so that a slow moment of the machine hits both. Run with -s to see the numbers."""
from __future__ import annotations

import random
import statistics
import time

from av_driver.cache.service import ObjectService
from av_driver.cache.store import Cache
from av_driver.fs import learn
from av_driver.fs.host import MountHost
from av_driver.io.engine import Engine
from av_driver.rules import admission
from av_sdk.storage import FileEntry, Piece, Snapshot

from ..io.faultsource import FaultySource

PIECES, SIZE = 48, 256 * 1024
LATENCY, BYTES_PER_SECOND = 0.02, 125_000_000  # a 1 Gbit/s link with 20 ms delay
WORK = 0.01  # what the job does with each tensor


class Slow(FaultySource):
    def read(self, digest, start=0, end=None, cancel=None):
        time.sleep(LATENCY)
        for block in super().read(digest, start, end, cancel):
            time.sleep(len(block) / BYTES_PER_SECOND)
            yield block


def test_the_third_run_waits_much_less(tmp_path):
    source = Slow(block=64 * 1024)
    digests = [source.add(random.Random(n).randbytes(SIZE)) for n in range(PIECES)]
    pieces = tuple(Piece(d, n * SIZE, SIZE, f"t{n}") for n, d in enumerate(digests))
    snapshot = Snapshot("c", "main", 0.0, {"m.safetensors": FileEntry("m.safetensors", PIECES * SIZE, "h", "blob", "layered", pieces)})
    order = random.Random(7).sample(range(PIECES), PIECES)

    def run(name: str) -> float:
        cache = Cache(tmp_path / name, budget_bytes=1 << 30, min_free_bytes=0)
        engine = Engine(source, cache.partial_dir(), workers=8)
        try:
            service = ObjectService(cache, engine, "scope")
            host = MountHost(snapshot, service)
            host.trace = learn.Trace()
            started = time.perf_counter()
            predicted, ahead = learn.plan("train", snapshot, PIECES * SIZE)
            service.warm(ahead, admission.READAHEAD)
            ino = host.lookup(1, "m.safetensors")
            handle = host.open(ino)
            for index in order:
                assert len(host.read(handle, index * SIZE, SIZE)) == SIZE
                time.sleep(WORK)
            spent = time.perf_counter() - started
            host.release(handle)
            learn.record("train", host.trace.parts(), predicted)
            service.close()
            return spent
        finally:
            engine.close()
            cache.close()

    learn.set_on(True)
    run("teach-1"), run("teach-2")
    plain, learned = [], []
    for turn in range(3):
        learn.set_on(False)  # what was learned stays; nothing is fetched ahead
        plain.append(run(f"plain-{turn}"))
        learn.set_on(True)
        learned.append(run(f"learned-{turn}"))
    without, with_it = statistics.median(plain), statistics.median(learned)
    print(f"\nlearned loading: without {without:.2f} s, with {with_it:.2f} s (medians of 3)")
    assert learn.status()["on"] and with_it < 0.8 * without
