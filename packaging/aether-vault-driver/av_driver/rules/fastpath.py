"""When a mount's compiled read path may answer a read without the interpreter, and which parts of which verified pieces it
copies. The C++ side is `native/src/fastread.cpp`, tested against these. Modelled in `formal/AetherVaultFormal/DriverFastPath.lean`."""
from __future__ import annotations

from collections.abc import Sequence

SECONDS = 2.0  # an arming lasts this long, so a right that was taken away ends soon after


def may_arm(writable: bool, strict: bool, verify_always: bool, safe_mode: bool, plain_file: bool, active: bool) -> bool:
    """Only a plain file of a read-only mount whose bytes need no check at every read."""
    return plain_file and active and not (writable or strict or verify_always or safe_mode)


def way(enabled: bool, armable: bool, allowed: bool, one_piece: bool, cached: bool, handed: int, plain: int) -> str:
    """How an open of a file is answered when the kernel could read it itself: "new" hands the file over, "keep" joins the
    opens that already have it, "plain" asks the Driver at every read, "refuse" fails the open. `handed` and `plain` count
    the opens of this file that are running."""
    if handed > 0:
        return "keep" if armable and allowed else "refuse"
    return "new" if enabled and armable and allowed and one_piece and cached and plain == 0 else "plain"


def expired(age: float) -> bool:
    return age >= SECONDS


def covered(pieces: Sequence[tuple[int, int]], size: int, offset: int, length: int) -> list[tuple[int, int, int]] | None:
    """For armed pieces `(start, length)`, sorted and not overlapping: the `(piece, position in it, bytes)` that make up the
    read, cut at the end of the file, or None when a byte of it is in no armed piece."""
    if offset >= size:
        return []
    end = offset + min(length, size - offset)
    out: list[tuple[int, int, int]] = []
    for index, (start, count) in enumerate(pieces):
        if offset >= end:
            break
        if offset < start:
            return None
        if offset < start + count:
            take = min(end, start + count) - offset
            out.append((index, offset - start, take))
            offset += take
    return out if offset >= end else None
