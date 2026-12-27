"""How far ahead a mount reads (Lean model: `DriverReadahead`)."""
from __future__ import annotations


def window(enabled: bool, pressure: bool, run_reads: int, run_bytes: int, budget: int) -> int:
    """Bytes to read ahead of a file read in order: none when switched off, under memory pressure or before two reads in a row;
    afterwards as many bytes as were read in the run, never more than the budget."""
    if not enabled or pressure or run_reads < 2:
        return 0
    return min(budget, run_bytes)
