"""What a mount promises when something is missing (`--guarantee`). Unverified bytes are never served in any mode."""
from __future__ import annotations

from collections.abc import Iterable

ON_DEMAND, STRICT, OFFLINE, COMPLETE = "on-demand", "strict", "offline", "complete"
MODES = (ON_DEMAND, STRICT, OFFLINE, COMPLETE)
LEVELS = ("stamp", "session", "always")  # weakest first


def may_fetch(mode: str) -> bool:
    return mode != OFFLINE


def accepts_commit(mode: str, verified: bool, allowed_unverified: bool) -> bool:
    """A commit that cannot be re-hashed is taken only when asked for, and never by `strict` or `complete`."""
    return verified or (allowed_unverified and mode not in (STRICT, COMPLETE))


def verify_level(mode: str, configured: str) -> str:
    """How often cached bytes are checked again: `strict` on every use, `complete` at least once per start."""
    if mode == STRICT:
        return "always"
    if mode == COMPLETE and configured == "stamp":
        return "session"
    return configured


def ready(mode: str, selected: Iterable[str], held: Iterable[str]) -> bool:
    """May the mount be handed out? `complete` only when every selected piece is verified and protected."""
    if mode != COMPLETE:
        return True
    have = set(held)
    return all(piece in have for piece in selected)


def missing(files: Iterable[tuple[str, Iterable[str]]], present: Iterable[str]) -> list[str]:
    """The files that cannot be read without the network: some piece of theirs is not here."""
    have = set(present)
    return [path for path, pieces in files if any(piece not in have for piece in pieces)]
