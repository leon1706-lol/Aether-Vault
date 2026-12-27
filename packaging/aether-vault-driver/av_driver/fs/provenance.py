"""Where the bytes of a mounted file came from (`driver-provenance-1.0`). Asking reads and downloads nothing."""
from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import Any

from av_driver.rules import provenance
from av_sdk.storage import FileEntry

SCHEMA = "driver-provenance-1.0"
FOLDER = ".av-provenance"
Seen = Mapping[tuple[int, str], tuple[bool, float]]  # (piece index, digest) -> (checked as a whole, when)


def document(commit: str, entry: FileEntry, seen: Seen) -> dict[str, Any]:
    observed = [(index, digest, whole) for (index, digest), (whole, _when) in list(seen.items())]
    pieces = []
    for index, piece in enumerate(entry.pieces):
        found = seen.get((index, piece.digest))
        pieces.append({"name": piece.name, "digest": piece.digest, "offset": piece.offset, "size": piece.size,
                       "state": provenance.piece_state(index, piece.digest, observed),
                       "verified_at": None if found is None else
                       datetime.datetime.fromtimestamp(found[1], datetime.timezone.utc).isoformat(timespec="seconds")})
    return {"schema": SCHEMA, "file": entry.path, "commit": commit, "object": entry.hash, "size": entry.size,
            "verified": provenance.all_verified([p.digest for p in entry.pieces], observed), "pieces": pieces}
