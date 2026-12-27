"""Which `.zip` and `.tar` archives may be shown as folders (`--archives`, Lean model: `DriverArchive`)."""
from __future__ import annotations

from collections.abc import Sequence

MEMBERS, RATIO = 100_000, 1000


def problem(extents: Sequence[tuple[int, int, int]], archive_size: int, members: int = MEMBERS, ratio: int = RATIO) -> str | None:
    """Why the members (start, stored bytes, real bytes) cannot be shown, or None: too many, one reaching outside the
    archive, two sharing bytes, or one that unpacks to more than `ratio` times its size."""
    if len(extents) > members:
        return f"it has more than {members} members"
    end = 0
    for start, stored, real in sorted(extents):
        if start < 0 or stored < 0 or start + stored > archive_size:
            return "a member reaches outside the archive"
        if start < end:
            return "two members share bytes"
        if real > stored * ratio:
            return "a member unpacks to implausibly much"
        end = start + stored
    return None


def safe_name(parts: Sequence[str]) -> bool:
    """No member name may leave its folder on any system."""
    return bool(parts) and all(p not in ("", ".", "..") and not any(c in p for c in "/\\:\0") for p in parts)
