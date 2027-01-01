"""SHA-256 of a whole file, through the C++ core when it is installed.

Hashing that happens while bytes move (a download, a copy, an upload) stays where the bytes move. The migration verifier
keeps its own code on purpose: it must share none with what it checks. The Driver has its own too, since it may import
only `av_sdk.storage`."""
from __future__ import annotations

import hashlib
from collections.abc import Callable
from pathlib import Path

BLOCK = 1 << 20


def sha256_python(path: str | Path, between: Callable[[], None] | None = None) -> str:
    """The same digest without the C++ core. `between` is called before each block is hashed (cancellation)."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while block := handle.read(BLOCK):
            if between is not None:
                between()
            digest.update(block)
    return digest.hexdigest()


def sha256_file(path: str | Path, between: Callable[[], None] | None = None) -> str:
    """Hex SHA-256 of the file; `OSError` when it cannot be read. With `between`, the Python loop is used."""
    if between is None:
        try:
            import aether_core  # type: ignore[import-not-found]

            return str(aether_core.hash_file(str(path)))
        except Exception:  # not installed, or it could not read the file: the loop below says why
            pass
    return sha256_python(path, between)
