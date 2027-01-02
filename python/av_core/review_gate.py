"""The improver-promotion review rule (exit 19 when it denies)."""
from __future__ import annotations


def review_decision(decisions: list[str], open_critiques: int) -> tuple[bool, str | None]:
    """(allowed, reason): at least one `approve` is needed and no critique may stay open
    (resolve or waive it first)."""
    if not any(d == "approve" for d in decisions):
        return False, "require_review: no approving review on file for this improver version"
    if open_critiques:
        return False, (f"require_review: {open_critiques} open critique(s) must be "
                       "resolved or waived first")
    return True, None
