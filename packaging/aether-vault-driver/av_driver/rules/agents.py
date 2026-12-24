"""What an agent may do with a mount (`av driver access`, Lean model: `DriverAgent`). The person owning the PC is not an
agent and is not asked here."""
from __future__ import annotations

from collections.abc import Sequence

READ, OVERLAY, COMMIT = 0, 1, 2
MODES = {"read-only": READ, "overlay": OVERLAY, "commit": COMMIT}


def decide(known: bool, frozen: bool, wanted: int, rules: Sequence[tuple[bool, int | None]]) -> bool:
    """`rules` are the ones naming this agent and this mount, as (allow, mode). Allowing a mode allows the weaker ones;
    denying a mode denies it and the stronger ones, without a mode everything. A deny wins, unknown agents get nothing,
    and nothing frozen can be written."""
    if not known or (frozen and wanted > READ):
        return False
    if any(not allow and (mode is None or mode <= wanted) for allow, mode in rules):
        return False
    return any(allow and (mode is None or wanted <= mode) for allow, mode in rules)
