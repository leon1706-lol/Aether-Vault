"""Conflict markers for text files: a three-way line merge that marks only the regions both sides changed."""
from __future__ import annotations

from difflib import SequenceMatcher

LIMIT = 1024 * 1024  # larger files are not merged line by line


def as_text(data: bytes) -> str | None:
    """`data` as text, or None when it is binary or too large to merge by lines."""
    if len(data) > LIMIT or b"\0" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _changes(base: list[str], side: list[str], label: int) -> list[tuple[int, int, int, list[str]]]:
    return [(i1, i2, label, side[j1:j2])
            for tag, i1, i2, j1, j2 in SequenceMatcher(None, base, side, autojunk=False).get_opcodes() if tag != "equal"]


def _apply(base: list[str], changes, low: int, high: int) -> list[str]:
    out, at = [], low
    for start, end, _, lines in changes:
        out += base[at:start] + lines
        at = end
    return out + base[at:high]


def _closed(lines: list[str]) -> str:
    text = "".join(lines)
    return text if not text or text.endswith("\n") else text + "\n"


def merge_text(base: str, ours: str, theirs: str, our_name: str, their_name: str) -> str:
    old = base.splitlines(keepends=True)
    changes = sorted(_changes(old, ours.splitlines(keepends=True), 0) + _changes(old, theirs.splitlines(keepends=True), 1),
                     key=lambda c: (c[0], c[1]))
    out: list[str] = []
    done, index = 0, 0
    while index < len(changes):
        low, high = changes[index][0], changes[index][1]
        group = [changes[index]]
        index += 1
        while index < len(changes) and changes[index][0] <= high:  # touching regions are one conflict, as in Git
            high = max(high, changes[index][1])
            group.append(changes[index])
            index += 1
        mine = [c for c in group if c[2] == 0]
        other = [c for c in group if c[2] == 1]
        left, right = _apply(old, mine, low, high), _apply(old, other, low, high)
        out += old[done:low]
        if not other or left == right:
            out += left
        elif not mine:
            out += right
        else:
            out.append(f"<<<<<<< {our_name}\n{_closed(left)}=======\n{_closed(right)}>>>>>>> {their_name}\n")
        done = high
    return "".join(out + old[done:])


def has_markers(text: str) -> bool:
    lines = text.splitlines()
    return any(line.startswith("<<<<<<< ") for line in lines) and any(line.startswith(">>>>>>> ") for line in lines)
