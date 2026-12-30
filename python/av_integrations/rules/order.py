"""The order several projects are moved in: what another depends on comes first, and whatever sits in or behind a
circle comes last, in the order given. Proven in `formal/AetherVaultFormal/MigrationOrder.lean`."""
from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence


def order(projects: Sequence[str], needs: Mapping[str, Collection[str]]) -> tuple[list[str], list[str]]:
    """`(everything in the order to move it, those that could not wait for what they need)`."""
    present, done = set(projects), set()
    placed: list[str] = []
    while True:
        ready = next((p for p in projects if p not in done and all(n in done or n not in present
                                                                 for n in needs.get(p, ()))), None)
        if ready is None:
            stuck = [p for p in projects if p not in done]
            return placed + stuck, stuck
        placed.append(ready)
        done.add(ready)
