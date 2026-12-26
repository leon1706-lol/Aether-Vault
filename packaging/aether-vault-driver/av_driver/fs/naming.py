"""Names a platform cannot show: reserved device names, forbidden characters, and names that differ only in case. A mount fails on
them with the list, or `--rename-conflicts` shows them under a changed name; the commit itself is never changed."""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable

_DEVICES = {"con", "prn", "aux", "nul", *(f"{kind}{n}" for kind in ("com", "lpt") for n in range(10))}
_FORBIDDEN = '<>:"|?*\\'
_SUSPECT = re.compile(r'[<>:"|?*\\\x00-\x1f]|[. ]$')  # nearly every name has neither and needs no closer look


def _fold(name: str, system: str) -> str:
    if system == "windows":
        return name.casefold()
    if system == "macos":
        return unicodedata.normalize("NFC", name).casefold()
    return name


def _shown(name: str, system: str) -> str:
    """The name itself, or the closest one the system accepts."""
    if system != "windows" or not (_SUSPECT.search(name) or name.partition(".")[0].rstrip(" ").casefold() in _DEVICES):
        return name
    clean = "".join("_" if c in _FORBIDDEN or ord(c) < 32 else c for c in name)
    kept = clean.rstrip(". ")
    clean = kept + "_" * (len(clean) - len(kept))
    stem, dot, rest = clean.partition(".")
    return f"{stem}_{dot}{rest}" if stem.rstrip(" ").casefold() in _DEVICES else clean


def showable(name: str, system: str) -> bool:
    """Whether the system can show this one name unchanged."""
    return _shown(name, system) == name


def _numbered(name: str, n: int) -> str:
    stem, dot, rest = name.rpartition(".")
    return f"{stem} ({n}).{rest}" if dot and stem else f"{name} ({n})"


def plan(paths: Iterable[str], system: str) -> tuple[dict[str, str], list[str]]:
    """(path -> shown path for every path, what had to change and why). Siblings are decided in sorted order, so the same commit
    always shows the same names: the first of two clashing names keeps its own."""
    ordered = sorted(paths)
    shown: dict[str, str] = {"": ""}  # original prefix -> shown prefix
    taken: dict[str, set[str]] = {}
    problems: list[str] = []
    prefixes = {"/".join(parts[:depth]) for parts in (p.split("/") for p in ordered) for depth in range(1, len(parts) + 1)}
    for prefix in sorted(prefixes, key=lambda p: (p.count("/"), p)):
        parent, _, name = prefix.rpartition("/")
        siblings = taken.setdefault(shown[parent], set())
        usable = _shown(name, system)
        candidate, n = usable, 1
        while _fold(candidate, system) in siblings:
            n += 1
            candidate = _numbered(usable, n)
        siblings.add(_fold(candidate, system))
        shown[prefix] = f"{shown[parent]}/{candidate}" if shown[parent] else candidate
        if candidate != name:
            why = "is not a valid name here" if usable != name else "differs only in case from another name"
            problems.append(f"{prefix} {why}")
    return {path: shown[path] for path in ordered}, problems
