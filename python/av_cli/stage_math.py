"""The staging worker arithmetic as pure functions (env, profile and RAM probes stay in core)."""
from __future__ import annotations


def pool_size(threads: int, cpu_count: int, pool_max: int) -> int:
    """Python hashing pool: an explicit `threads` wins over the CPU count; always in 1..pool_max (floor 1)."""
    n = threads if threads > 0 else cpu_count
    return max(1, min(n, pool_max))


def worker_budget_mb(buffer_cap_bytes: int) -> int:
    """Worst-case resident MB of one staging worker: the layer buffer plus 2 MB of read buffer and header."""
    return buffer_cap_bytes // (1024 * 1024) + 2


def stage_workers(threads: int, pool: int, available_mb: float | None, reserve_mb: int,
                  budget_mb: int, hard_max: int | None) -> int:
    """`pool` capped by what free RAM holds and by `hard_max`; `threads == 1` is always serial; floor 1."""
    if threads == 1:
        return 1
    workers = pool
    if available_mb is not None:
        workers = min(workers, max(1, int((available_mb - reserve_mb) // budget_mb)))
    if hard_max is not None and hard_max > 0:
        workers = min(workers, hard_max)
    return max(1, workers)


def native_cap(requested: int, ceiling: int) -> int:
    """C++ pool cap: the requested value clamped into 1..ceiling."""
    return max(1, min(int(requested), ceiling))
