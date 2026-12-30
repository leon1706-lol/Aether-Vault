"""A writable view over a pinned base, and what a commit of it contains (Lean model: `DriverOverlay`)."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

Tree = dict[str, Any]
Change = dict[str, Any]  # path -> new content, or None for a deletion
WRITE, DELETE, RENAME = 0, 1, 2


def step(tree: Mapping[str, Any], op: tuple[int, str, Any]) -> Tree:
    """The tree after one operation: ("write", path, content), ("delete", path), ("rename", src, dst). A rename of an absent
    source or onto itself changes nothing. The input is never modified."""
    out = dict(tree)
    apply_step(out, op)
    return out


def apply_step(out: Tree, op: tuple[int, str, Any]) -> None:
    """`step` in place: what a mounted folder with many files uses, so that one change costs one change."""
    kind, first, second = op
    if kind == WRITE:
        out[first] = second
    elif kind == DELETE:
        out.pop(first, None)
    elif first in out and first != second:
        out[second] = out.pop(first)


def run(base: Mapping[str, Any], ops: Sequence[tuple[int, str, Any]]) -> Tree:
    view: Tree = dict(base)
    for op in ops:
        view = step(view, op)
    return view


def diff(base: Mapping[str, Any], view: Mapping[str, Any]) -> Change:
    """Paths whose content differs: the new content, or None when the path is gone."""
    changes: Change = {path: content for path, content in view.items() if base.get(path, _MISSING) != content}
    changes.update({path: None for path in base if path not in view})
    return changes


def apply(base: Mapping[str, Any], changes: Mapping[str, Any]) -> Tree:
    out: Tree = dict(base)
    for path, content in changes.items():
        if content is None:
            out.pop(path, None)
        else:
            out[path] = content
    return out


def gate(base_tip: str | None, current_tip: str | None, is_new_branch: bool) -> bool:
    """Whether a commit may go ahead: the branch is still where the mount saw it, or the target branch is new."""
    return is_new_branch or base_tip == current_tip


_MISSING = object()
