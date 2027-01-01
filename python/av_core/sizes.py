"""Byte counts for people."""
from __future__ import annotations


def size_text(count: float) -> str:
    """A byte count in the largest unit that keeps it readable (1 KB = 1024 bytes)."""
    if count < 1024:
        return f"{count:.0f} B"
    for unit in ("KB", "MB", "GB"):
        count /= 1024
        if count < 1024:
            return f"{count:.1f} {unit}"
    return f"{count / 1024:.1f} TB"
