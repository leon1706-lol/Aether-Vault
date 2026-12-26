"""What two versions of a file share, piece by piece: only the other pieces have to travel."""
from __future__ import annotations

from dataclasses import dataclass

from av_sdk import storage


@dataclass(frozen=True)
class Reuse:
    shared_bytes: int
    new_bytes: int
    new_pieces: dict[str, int]  # digest -> size, what `ObjectService.warm` takes


def reuse(old: storage.FileEntry | None, new: storage.FileEntry) -> Reuse:
    have = {piece.digest for piece in old.pieces} if old is not None else set()
    fetch = {piece.digest: piece.size for piece in new.pieces if piece.digest not in have}
    fresh = sum(fetch.values())
    return Reuse(sum(p.size for p in new.pieces if p.digest in have), fresh, fetch)


def changed(old: storage.Snapshot, new: storage.Snapshot) -> dict[str, Reuse]:
    """Every file of `new` whose content differs from `old`."""
    return {path: reuse(old.files.get(path), entry) for path, entry in new.files.items()
            if path not in old.files or old.files[path].hash != entry.hash}
