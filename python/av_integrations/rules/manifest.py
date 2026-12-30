"""The root of a set of manifest rows: the same rows give the same root in any order. Proven in
`formal/AetherVaultFormal/MigrationManifest.lean`."""
from __future__ import annotations

from collections.abc import Callable, Sequence


def root(leaves: Sequence[str], join: Callable[[str, str], str], empty: str) -> str:
    """Pairs the sorted leaves level by level; an odd one out goes up unchanged."""
    level = sorted(leaves)
    while len(level) > 1:
        level = [join(level[i], level[i + 1]) if i + 1 < len(level) else level[i] for i in range(0, len(level), 2)]
    return level[0] if level else empty
