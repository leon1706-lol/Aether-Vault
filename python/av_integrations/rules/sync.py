"""One thing on two sides (a branch, a tag, a file) against what both held after the last round. Nothing is overwritten
that changed and is not kept, and a deleted thing does not come back without a new edit. Proven in
`formal/AetherVaultFormal/SyncDecision.lean`."""
from __future__ import annotations

from typing import NamedTuple

POLICIES = ("source", "av", "branch", "ask")


class Outcome(NamedTuple):
    decision: str  # same, ours, theirs, conflict or open (a conflict already set aside)
    here: str | None
    there: str | None
    kept: tuple[str | None] | None  # a replaced or refused value that has to be stored beside
    base: str | None
    seen: tuple[str | None] | None


def judge(base: str | None, here: str | None, there: str | None, seen: tuple[str | None] | None = None,
          follows: bool = True) -> str:
    """`None` is "not there". `follows` is false when the source's new value does not continue the old one."""
    if here == there:
        return "same"
    if there == base:
        return "ours"
    if here == base and follows:
        return "theirs"
    return "open" if seen == (there,) else "conflict"


def step(base: str | None, here: str | None, there: str | None, seen: tuple[str | None] | None = None,
         follows: bool = True, two_way: bool = False, policy: str = "branch") -> Outcome:
    """What both sides hold after this round."""
    if policy not in POLICIES:
        raise ValueError(f"a conflict is settled by one of {', '.join(POLICIES)}")
    decision = judge(base, here, there, seen, follows)
    if decision == "same":
        return Outcome(decision, here, there, None, here, None)
    if decision == "theirs":
        return Outcome(decision, there, there, None, there, None)
    if decision == "ours":
        if two_way:
            return Outcome(decision, here, here, None, here, None)
        return Outcome(decision, here, there, None, base, seen)
    if decision == "conflict":
        if policy == "source":
            return Outcome(decision, there, there, (here,), there, None)
        if policy == "av" and two_way:
            return Outcome(decision, here, here, (there,), here, None)
        if policy == "av":
            return Outcome(decision, here, there, None, base, (there,))
        if policy == "branch":
            return Outcome(decision, here, there, (there,), base, (there,))
    return Outcome(decision, here, there, None, base, seen)
