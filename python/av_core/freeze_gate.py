"""Which actions a project freeze blocks."""
from __future__ import annotations

BLOCKED_WHEN_FROZEN = frozenset({"promote", "self_edit"})


def frozen_blocks(frozen: bool, action: str) -> bool:
    """True when `action` must be refused: only promotions and self-edits, and only while frozen.
    Reads and rollbacks are never blocked."""
    return frozen and action in BLOCKED_WHEN_FROZEN
