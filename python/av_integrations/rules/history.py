"""The order in which revisions are imported: every parent before its children, each revision once. Proven in
`formal/AetherVaultFormal/ImportOrder.lean`."""
from __future__ import annotations

from collections.abc import Sequence


def order_revisions(revisions: Sequence[tuple[str, Sequence[str]]]) -> tuple[list[str], str]:
    """`(ids in import order, "")`, or `([], why)`. Among revisions that are ready, the order given is kept."""
    parents: dict[str, list[str]] = {}
    for identifier, above in revisions:
        if identifier in parents:
            return [], f"twice: {identifier}"
        parents[identifier] = list(above)
    for identifier, listed in parents.items():
        for parent in listed:
            if parent not in parents:
                return [], f"unknown parent: {parent}"
    done: set[str] = set()
    order: list[str] = []
    for start in parents:
        path, chain = [start], {start}  # what leads from `start` to the revision looked at
        while path:
            current = path[-1]
            if current in done:
                chain.discard(path.pop())
                continue
            waiting = [p for p in parents[current] if p not in done]
            if not waiting:
                done.add(current)
                order.append(current)
                chain.discard(path.pop())
                continue
            if waiting[0] in chain:
                return [], f"cycle: {waiting[0]}"
            chain.add(waiting[0])
            path.append(waiting[0])
    return order, ""
