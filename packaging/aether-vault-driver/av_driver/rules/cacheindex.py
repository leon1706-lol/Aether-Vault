"""What a rebuilt cache index lists and grants (Lean model: `DriverIndexRebuild`)."""
from __future__ import annotations

DIGEST_LEN = 64


def listed(name_len: int, is_file: bool) -> bool:
    """Only a regular file named like a digest becomes an index entry."""
    return is_file and name_len == DIGEST_LEN


def rebuild(files: list[tuple[int, int, bool]]) -> list[int]:
    """Ids of the files (id, name length, is a file) a rebuilt index lists, in order."""
    return [file_id for file_id, name_len, is_file in files if listed(name_len, is_file)]


def grants_after_rebuild(grants: list[tuple[str, int]]) -> list[tuple[str, int]]:
    """A rebuild restores sizes only: nobody gains a right, and rights that were there are not trusted back."""
    del grants
    return []


def usable(name_len: int, is_file: bool, intact: bool) -> bool:
    """A listed entry is served only when its bytes are intact: the first open after a rebuild hashes them."""
    return listed(name_len, is_file) and intact
