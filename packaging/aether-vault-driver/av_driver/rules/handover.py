"""Which downloaded files the cache may store without hashing them again: those the engine hashed while writing them, each
once. Modelled in `formal/AetherVaultFormal/DriverHashOnce.lean`."""
from __future__ import annotations

from typing import TypeVar

Path = TypeVar("Path")


def arrived(held: set[Path], path: Path, wanted: str, got: str) -> None:
    """A transfer ended: the file is vouched for only when its bytes hash to the name asked for."""
    if got == wanted:
        held.add(path)
    else:
        held.discard(path)


def take(held: set[Path], path: Path) -> bool:
    """The vouching, given once."""
    if path not in held:
        return False
    held.discard(path)
    return True
