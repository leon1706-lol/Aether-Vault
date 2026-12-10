"""Budget arithmetic: which dimensions are over their limit."""
from __future__ import annotations


def exceeded_dims(compute_used: float, compute_limit: float | None,
                  storage_used: int, storage_limit: int | None,
                  steps_used: int, step_limit: int | None) -> list[str]:
    """A dimension is exceeded when it has a limit and usage is strictly above it
    (usage exactly at the limit is still allowed)."""
    dims = []
    if compute_limit is not None and compute_used > compute_limit:
        dims.append("compute_seconds")
    if storage_limit is not None and storage_used > storage_limit:
        dims.append("storage_bytes")
    if step_limit is not None and steps_used > step_limit:
        dims.append("steps")
    return dims
