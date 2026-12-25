"""Which pieces a warm-up needs."""
from __future__ import annotations

import fnmatch
from collections.abc import Iterable

from av_sdk.storage import FileEntry, Snapshot


def chosen_files(snapshot: Snapshot, paths: Iterable[str] = ()) -> dict[str, FileEntry]:
    """All files, or those matching one of the `paths` (a folder prefix or a glob)."""
    wanted = [p.strip("/") for p in paths]
    return {path: entry for path, entry in snapshot.files.items()
            if not wanted or any(path == p or path.startswith(p + "/") or fnmatch.fnmatch(path, p) for p in wanted)}


def pieces_for(snapshot: Snapshot, paths: Iterable[str] = (), layers: Iterable[str] = ()) -> dict[str, int]:
    """digest -> size of every piece of the chosen files: all files, or those matching one of the `paths` (a folder prefix or a
    glob). `layers` narrows layered files (safetensors) to the named layers; files without layers are taken whole."""
    names = set(layers)
    out: dict[str, int] = {}
    for entry in chosen_files(snapshot, paths).values():
        chosen = entry.pieces
        if names and entry.kind == "layered":
            chosen = tuple(piece for piece in entry.pieces if piece.name in names or piece.name == "__header__")
        for piece in chosen:
            out[piece.digest] = piece.size
    return out
