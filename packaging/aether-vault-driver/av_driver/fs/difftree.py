"""Builds the folder of a difference mount: `old/`, `new/` and `CHANGES.json` from two pinned versions."""
from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from dataclasses import replace
from typing import Any

from av_driver.errors import DriverError
from av_driver.fs.layouts import Arranged, synthetic
from av_driver.rules import difftree
from av_sdk import storage

CHANGES = "CHANGES.json"
ANCESTORS = 100_000
Resolve = Callable[[str], storage.Snapshot]


def common_ancestor(first: storage.Snapshot, second: storage.Snapshot, resolve: Resolve) -> storage.Snapshot:
    """The nearest commit of `second`'s history that `first`'s history also has."""
    def walk(start: storage.Snapshot) -> Iterator[storage.Snapshot]:
        queue, seen = [start], {start.commit}
        while queue:
            snapshot = queue.pop(0)
            yield snapshot
            for parent in snapshot.parents:
                if parent not in seen and len(seen) < ANCESTORS:
                    seen.add(parent)
                    queue.append(resolve(parent))

    known = {snapshot.commit for snapshot in walk(first)}
    for snapshot in walk(second):
        if snapshot.commit in known:
            return snapshot
    raise DriverError("validation", "the two versions have no common ancestor: use A..B")


def _parts(before: storage.FileEntry, after: storage.FileEntry) -> dict[str, list[str]] | None:
    """Which tensors differ, for two versions of a file stored as named layers."""
    if before.kind != "layers" or after.kind != "layers":
        return None
    old = {p.name: p.digest for p in before.pieces if p.name != "__header__"}
    new = {p.name: p.digest for p in after.pieces if p.name != "__header__"}
    added, removed, changed = difftree.sides(old, new)
    return {"added": added, "removed": removed, "changed": changed}


def report(first: storage.Snapshot, second: storage.Snapshot) -> dict[str, Any]:
    old = {path: entry.hash for path, entry in first.files.items()}
    new = {path: entry.hash for path, entry in second.files.items()}
    added, removed, changed = difftree.sides(old, new)
    renamed = difftree.renames(old, new, added, removed)
    gone, fresh = {a for a, _ in renamed}, {b for _, b in renamed}
    tensors = {path: parts for path in changed if (parts := _parts(first.files[path], second.files[path])) is not None}
    return {"from": first.commit, "to": second.commit, "added": [p for p in added if p not in fresh],
            "removed": [p for p in removed if p not in gone], "changed": changed,
            "renamed": [{"from": a, "to": b} for a, b in renamed], "tensors": tensors}


def build(text: str, resolve: Resolve) -> Arranged:
    parsed = difftree.split_range(text)
    if parsed is None:
        raise DriverError("validation", f"--diff takes A..B or A...B, got '{text}'")
    first, second = resolve(parsed[0]), resolve(parsed[1])
    if parsed[2]:
        first = common_ancestor(first, second, resolve)
    added, removed, changed = difftree.sides({p: e.hash for p, e in first.files.items()},
                                             {p: e.hash for p, e in second.files.items()})
    made: dict[str, bytes] = {}
    files = {}
    for side, snapshot, paths in (("old", first, removed + changed), ("new", second, added + changed)):
        for path in paths:
            files[f"{side}/{path}"] = replace(snapshot.files[path], path=f"{side}/{path}")
    body = json.dumps(report(first, second), indent=2).encode()
    files[CHANGES] = synthetic(CHANGES, body, made)
    return Arranged(replace(second, files=files, requested=text, verified=first.verified and second.verified), made)
