"""Company rules on a mount (Lean model: `DriverPolicy`): a limit is never above the user's own or the company's, and a
refusal of either wins."""
from __future__ import annotations

from collections.abc import Sequence

MODES = ("read-only", "overlay", "commit", "writeback")


def limit(local: int | None, company: int | None) -> int | None:
    """The lower of the limits that are set; None when neither is."""
    if local is None:
        return company
    if company is None:
        return local
    return min(local, company)


def allows(modes: Sequence[int] | None, mode: int, signed_only: bool, signed: bool) -> bool:
    """`modes`: the company's allowed modes as numbers, None when it names none."""
    return (modes is None or mode in modes) and (signed or not signed_only)
