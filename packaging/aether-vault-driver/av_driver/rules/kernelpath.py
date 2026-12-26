"""When a file may be handed to the kernel module, and what the module itself accepts. The C side of the checks is
`packaging/aether-vault-kmod/src/avfs_rules.h`, tested against these. Modelled in `formal/AetherVaultFormal/DriverKernel.lean`."""
from __future__ import annotations

from collections.abc import Sequence

NAME_MAX = 255
PATH_MAX = 4095


def offer(complete: bool, verified: bool, protected: bool, writable: bool) -> bool:
    """The kernel serves without asking anyone, so only a whole, checked file that cannot be evicted or changed."""
    return complete and verified and protected and not writable


def path_accepted(parts: Sequence[str]) -> bool:
    """A relative path as `/`-separated names: no empty name, no `.` or `..`, no zero byte, within the length limits."""
    if not parts:
        return False
    total = len(parts) - 1
    for part in parts:
        size = len(part.encode("utf-8"))
        if part in ("", ".", "..") or "/" in part or "\0" in part or size > NAME_MAX:
            return False
        total += size
    return total <= PATH_MAX


def read_length(size: int, offset: int, length: int) -> int:
    """Bytes a read of `length` at `offset` returns from a file of `size` bytes."""
    return max(0, min(length, size - offset)) if offset >= 0 else 0
