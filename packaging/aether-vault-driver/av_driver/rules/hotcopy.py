"""When a file gets one contiguous verified copy, when it counts as present, and when it may go (Lean model: `DriverHotCopy`)."""
from __future__ import annotations

FULL_READS = 2


def wanted(performance: bool, full_reads: int) -> bool:
    """Only the Performance profile, and only a file that was read in full at least twice."""
    return performance and full_reads >= FULL_READS


def visible(verified: bool, matches: bool) -> bool:
    """A copy is served only after it was fully verified and its hash equals the file's."""
    return verified and matches


def may_remove(other_copies: int) -> bool:
    """A hot copy goes only while its content is still held elsewhere (the verified pieces): never the last copy."""
    return other_copies >= 1
