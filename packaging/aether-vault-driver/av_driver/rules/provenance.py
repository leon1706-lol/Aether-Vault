"""What may be said about where a mounted file's bytes came from: a piece counts as verified only when bytes of exactly that
piece (its place in the file and its digest) were read through the verifying cache."""
from __future__ import annotations

from collections.abc import Iterable, Sequence

VERIFIED, PARTLY, UNREAD = "verified", "partly verified", "not read yet"


def piece_state(index: int, digest: str, seen: Iterable[tuple[int, str, bool]]) -> str:
    """`seen` holds (index, digest, the whole piece was checked). A piece read by blocks is only partly verified."""
    found = UNREAD
    for place, value, whole in seen:
        if place == index and value == digest:
            if whole:
                return VERIFIED
            found = PARTLY
    return found


def all_verified(pieces: Sequence[str], seen: Sequence[tuple[int, str, bool]]) -> bool:
    return all(piece_state(index, digest, seen) == VERIFIED for index, digest in enumerate(pieces))
