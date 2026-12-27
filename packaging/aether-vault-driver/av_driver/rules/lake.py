"""Data that is not in a repository: what may be served, what may be written back, and what a second copy is called.
Modelled in `formal/AetherVaultFormal/DriverLake.lean`."""
from __future__ import annotations


def may_serve(pinned: str, now: str) -> bool:
    """Only the version that was listed at mount time. Old and new bytes are never mixed."""
    return pinned == now


def may_upload(seen: str | None, current: str | None) -> bool:
    """A write replaces exactly what was seen (None: nothing was there)."""
    return seen == current


def record_holds(recorded: str | None, got: str) -> bool:
    """The first full download records the content's hash; later ones must match it."""
    return recorded is None or recorded == got


def conflict_name(path: str, stamp: str) -> str:
    """Where a write that lost against another writer goes: beside the file, never over it."""
    folder, slash, name = path.rpartition("/")
    stem, dot, suffix = name.rpartition(".")
    named = f"{stem}.conflict-{stamp}.{suffix}" if dot and stem else f"{name}.conflict-{stamp}"
    return folder + slash + named
