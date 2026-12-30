"""Hit rates of the Driver's two eviction orders on recorded access patterns, simulated with the store's own rules.

    python scripts/driver_eviction_traces.py

`one-list` is the order of Driver 1.0 (read once before read again, oldest first). `two-segments` caps the entries read again
at a share of the budget (`av_driver/rules/eviction.py`). The simulation drops at 95% of the budget down to 85%, as the store does.
"""
from __future__ import annotations

import random
import sys
from collections.abc import Iterator
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packaging" / "aether-vault-driver"))

from av_driver.rules import eviction  # noqa: E402

HIGH, LOW = 0.95, 0.85
Trace = list[tuple[str, int]]  # (object, size), one per read


def training_epochs() -> tuple[Trace, int]:
    """A data set larger than the cache, read epoch after epoch in a new order, with small files every few steps."""
    rng = random.Random(1)
    shards = [(f"shard{i}", 10) for i in range(200)]
    trace: Trace = []
    for _epoch in range(6):
        for place, shard in enumerate(rng.sample(shards, len(shards))):
            trace.append(shard)
            if place % 20 == 0:
                trace += [("tokenizer", 5), ("config", 1)]
    return trace, 1500


def layer_loads() -> tuple[Trace, int]:
    """Fine-tunes of one base model: the base layers are shared, some models are asked for far more often than others."""
    rng = random.Random(2)
    base = [(f"base{i}", 40) for i in range(12)]
    models = [base + [(f"m{m}-layer{i}", 40) for i in range(8)] for m in range(8)]
    trace: Trace = []
    for _load in range(120):
        trace += models[min(int(rng.expovariate(0.6)), len(models) - 1)]
    return trace, 1400


def large_scan() -> tuple[Trace, int]:
    """A set in constant use, interrupted by one pass over many files that are never read again."""
    hot = [(f"hot{i}", 10) for i in range(40)]
    trace: Trace = []
    for turn in range(3):
        trace += hot * 5
        trace += [(f"scan{turn}-{i}", 10) for i in range(500)]
        trace += hot
    return trace, 700


def moving_work() -> tuple[Trace, int]:
    """The work moves on: what was read again and again last week is not read any more."""
    rng = random.Random(3)
    trace: Trace = []
    for project in range(4):
        files = [(f"p{project}-{i}", 10) for i in range(60)]
        for _step in range(6):
            trace += rng.sample(files, len(files))
    return trace, 700


TRACES = (training_epochs, layer_loads, large_scan, moving_work)


def replay(trace: Trace, budget: int, segments: bool) -> Iterator[bool]:
    """Yields for each read whether it was a hit."""
    entries: dict[str, list[float]] = {}  # name -> [size, reads, last read, moved back at]
    used = 0
    for now, (name, size) in enumerate(trace, 1):
        found = entries.get(name)
        yield found is not None
        if found is not None:
            found[1:] = [found[1] + 1, now, 0]
            continue
        if used + size > budget * HIGH:
            if segments:
                again = sorted((e for e in entries.values() if e[1] >= 2 and not e[3]), key=lambda e: -e[2])
                for place, entry in enumerate(again[eviction.stay([int(e[0]) for e in again], budget):]):
                    entry[3] = now - place * 1e-6
            order = sorted(entries, key=lambda n: eviction.order_key(0, False, entries[n][1] >= 2 and not entries[n][3],
                                                                    max(entries[n][2], entries[n][3])))
            drop = eviction.plan([(int(entries[n][0]), False) for n in order], max(0, int(budget * LOW) - size))
            for index in drop:
                used -= int(entries.pop(order[index])[0])
        entries[name] = [size, 1, now, 0]
        used += size


def rates() -> dict[str, tuple[float, float]]:
    """Per trace: the share of reads answered from the cache with one list and with two segments."""
    result = {}
    for make in TRACES:
        trace, budget = make()
        one, two = (sum(replay(trace, budget, segments)) / len(trace) for segments in (False, True))
        result[make.__name__] = (one, two)
    return result


def main() -> int:
    print(f"{'trace':<18}{'one-list':>10}{'two-segments':>14}")
    for name, (one, two) in rates().items():
        print(f"{name:<18}{one:>10.1%}{two:>14.1%}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
