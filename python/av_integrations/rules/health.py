"""How healthy a migration is, 0 to 100. 90 and more always means that nothing is open. Proven in
`formal/AetherVaultFormal/MigrationStatus.lean`."""
from __future__ import annotations

from collections.abc import Sequence

#: the most a migration with anything failed, unchecked or open can reach
CAP = 89


def percent(done: int, total: int) -> int:
    return 100 if total == 0 else min(done, total) * 100 // total


def health(parts: Sequence[tuple[int, int]], problems: int) -> int:
    """The mean of the parts, each `(done, total)`; `problems` counts what failed, was not checked or is still open."""
    score = sum(percent(done, total) for done, total in parts) // len(parts) if parts else 100
    return min(score, CAP) if problems > 0 else score
