"""What to fetch ahead from earlier runs of a workload. Modelled in `formal/AetherVaultFormal/DriverReplay.lean`."""
from __future__ import annotations

MIN_RUNS = 2
USEFUL_PERCENT = 60


def predict(runs: list[list[str]], sizes: dict[str, int], budget: int, min_runs: int = MIN_RUNS) -> list[str]:
    """`runs` (oldest first) are the parts each earlier run read, in order; `sizes` the parts of the mounted commit. Returns
    parts of this commit seen in at least `min_runs` runs, in the latest run's order first, while they fit in `budget`."""
    seen: dict[str, int] = {}
    for run in runs:
        for key in set(run):
            seen[key] = seen.get(key, 0) + 1
    out: list[str] = []
    taken: set[str] = set()
    spent = 0
    for run in reversed(runs):
        for key in run:
            if key in taken or key not in sizes or seen[key] < min_runs or spent + sizes[key] > budget:
                continue
            taken.add(key)
            out.append(key)
            spent += sizes[key]
    return out


def still_useful(used: int, predicted: int) -> bool:
    """False when too little of what was fetched ahead got read: prefetching then costs more than it brings."""
    return used * 100 >= predicted * USEFUL_PERCENT
