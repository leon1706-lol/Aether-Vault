"""Checksum lists for large objects: how an object is cut into blocks and when a block may be served (Lean model: `DriverBlocks`)."""
from __future__ import annotations


def layout(size: int, block: int) -> list[tuple[int, int]]:
    """(offset, length) of every block of an object of `size` bytes: full blocks, then a shorter last one. Empty for size 0."""
    if block <= 0:
        raise ValueError("the block size must be positive")
    return [(offset, min(block, size - offset)) for offset in range(0, size, block)]


def serve_ok(hashes: list[str], index: int, digest: str) -> bool:
    """A block is served only when the list has an entry for it and it equals the digest of the bytes that arrived."""
    return 0 <= index < len(hashes) and hashes[index] == digest


def list_ok(expected: str, actual: str) -> bool:
    """A list is trusted only when its own digest is the one the commit names."""
    return expected == actual
