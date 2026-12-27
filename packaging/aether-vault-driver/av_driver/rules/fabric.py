"""Which nodes are home to an object, when a member counts as gone, and when a node may serve (Lean model:
`DriverFabric`). `scores` maps each member to its score for one object; the highest scores are its homes."""
from __future__ import annotations

ALIVE, SUSPECT, GONE = "alive", "suspect", "gone"
SUSPECT_AFTER, GONE_AFTER = 15, 60
GRANT_SECONDS = 900


def owners(scores: dict[str, int], copies: int) -> list[str]:
    """The `copies` members with the highest scores, best first; equal scores go by name, so every node agrees."""
    return sorted(scores, key=lambda name: (-scores[name], name))[:max(0, copies)]


def member_state(silent_seconds: int) -> str:
    if silent_seconds < SUSPECT_AFTER:
        return ALIVE
    return SUSPECT if silent_seconds < GONE_AFTER else GONE


def may_serve(signed: bool, now: int, issued: int, expires: int, same_project: bool, in_commit: bool) -> bool:
    """A grant counts only when it is signed by the group's signer, is current, was made for at most fifteen minutes,
    names this project, and the object belongs to its commit."""
    current = issued <= now < expires and expires - issued <= GRANT_SECONDS
    return signed and current and same_project and in_commit
