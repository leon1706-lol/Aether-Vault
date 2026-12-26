"""Folder names of an all-versions mount: every branch and tag is one folder, whatever characters its name holds, and no two
get the same folder. Modelled in `formal/AetherVaultFormal/DriverHistory.lean`."""
from __future__ import annotations

from collections import Counter

BAD = frozenset('%/\\:<>"|?*~')
RESERVED = frozenset(["CON", "PRN", "AUX", "NUL"] + [f"{stem}{i}" for stem in ("COM", "LPT") for i in range(1, 10)])


def encode(name: str) -> str:
    """One folder name for `name`, readable where possible: what a filesystem cannot take is written as `%XX`."""
    head = name.split(".")[0].upper() in RESERVED
    out = []
    for at, char in enumerate(name):
        unsafe = char in BAD or ord(char) < 32 or ord(char) == 127
        unsafe = unsafe or (at == len(name) - 1 and char in ". ") or (at == 0 and head)
        out.append(f"%{ord(char):02X}" if unsafe else char)
    return "".join(out)


def decode(folder: str) -> str:
    out, at = [], 0
    while at < len(folder):
        if folder[at] == "%" and at + 2 < len(folder):
            out.append(chr(int(folder[at + 1:at + 3], 16)))
            at += 3
        else:
            out.append(folder[at])
            at += 1
    return "".join(out)


def folders(names: list[str], fold_case: bool) -> list[str]:
    """The folder of each of the (distinct) `names`, in order. Where the system would see two as the same, both carry
    `~<position>`."""
    encoded = [encode(name) for name in names]
    keys = [e.casefold() if fold_case else e for e in encoded]
    seen = Counter(keys)
    return [f"{e}~{i or ''}" if seen[key] > 1 else e for i, (e, key) in enumerate(zip(encoded, keys))]
