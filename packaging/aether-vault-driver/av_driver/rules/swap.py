"""Switching the model on the card to another version (Lean model: `DriverSwap`): only tensors whose key (type, shape and
digest) changed are loaded, and a failed switch never leaves a mix that counts as usable."""
from __future__ import annotations

from collections.abc import Mapping, Set


def plan(old: Mapping[str, str], new: Mapping[str, str]) -> tuple[list[str], list[str]]:
    """(tensors to load, tensors whose old copy goes away)."""
    return [n for n in new if old.get(n) != new[n]], [n for n in old if new.get(n) != old[n]]


def outcome(old: Mapping[str, str], new: Mapping[str, str], loaded: Set[str], in_place: bool) -> tuple[dict[str, str], bool]:
    """(what is on the card afterwards, whether it may be used). Beside the old tensors a failure changes nothing; in place
    the old copies of changed tensors are already gone, so what is left is only usable when everything arrived."""
    load, free = plan(old, new)
    if all(n in loaded for n in load):
        return dict(new), True
    if not in_place:
        return dict(old), True
    held = {n: k for n, k in old.items() if n not in free}
    held.update({n: new[n] for n in load if n in loaded})
    return held, False
