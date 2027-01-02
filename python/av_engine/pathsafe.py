"""The one containment check for every path that comes from outside the working tree
(remote commit trees, stashes, sandbox ids): lexical rules first, then a walk that refuses
symlinks and junctions, so a hostile tree can neither name a path outside the repository
nor reach it through a link. A hostile local process swapping a directory for a link
between the check and the write is out of scope."""
from __future__ import annotations

import os
import stat
from pathlib import Path

from av_core.relpath import rel_path_problem

from av_engine.exceptions import UnsafePathError

_REPARSE_POINT = 0x400


def validate_rel_path(rel: object, *, windows: bool | None = None) -> str:
    """The normalised `a/b/c` form of a repository-relative path, or UnsafePathError.

    The rules are `av_core.relpath`'s, shared with the registry; `windows` forces the
    Windows-only ones on or off (default: the platform)."""
    problem = rel_path_problem(rel, windows=windows)
    if problem:
        shown = rel if not isinstance(rel, str) or len(rel) <= 40 else rel[:40] + "..."
        raise UnsafePathError(f"unsafe path {shown!r}: {problem}")
    return rel  # type: ignore[return-value]


def validate_tree_paths(paths, *, windows: bool | None = None) -> None:
    """Checks every path before the first filesystem write, so a bad one leaves the tree untouched."""
    for rel in paths:
        validate_rel_path(rel, windows=windows)


def _is_link(st: os.stat_result) -> bool:
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & _REPARSE_POINT)


def _walk(root: Path, parts: list[str], *, create: bool) -> Path:
    cur = root
    for part in parts:
        cur = cur / part
        try:
            st = os.lstat(cur)
        except FileNotFoundError:
            if create:
                os.mkdir(cur)
            continue
        if _is_link(st):
            raise UnsafePathError(f"unsafe path {cur}: a link on the way, refusing to follow it")
        if create and not stat.S_ISDIR(st.st_mode):
            raise UnsafePathError(f"unsafe path {cur}: a file is in the way of a directory")
    return cur


def safe_repo_path(root: Path, rel: str, *, follow_final: bool = False) -> Path:
    """`root/rel` once it is proven to stay inside `root`. Existing parent directories must not be
    links; the file itself must not be one either unless `follow_final` (deleting a link only
    removes the link)."""
    root = Path(root)
    parts = validate_rel_path(rel).split("/")
    cur = _walk(root, parts[:-1], create=False)
    dest = cur / parts[-1]
    try:
        final_is_link = _is_link(os.lstat(dest))
    except (FileNotFoundError, NotADirectoryError):  # the second: a parent is now a file, so there is nothing here
        final_is_link = False
    if final_is_link and not follow_final:
        raise UnsafePathError(f"unsafe path {rel!r}: the target is a link")
    real_root = os.path.realpath(root)
    real_parent = os.path.realpath(dest.parent)
    if os.path.commonpath([real_root, real_parent]) != real_root:
        raise UnsafePathError(f"unsafe path {rel!r}: resolves outside the repository")
    return dest


def ensure_parent_dirs(root: Path, rel: str) -> Path:
    """Creates `rel`'s parent directories one component at a time, refusing links, and returns
    the checked destination path."""
    root = Path(root)
    parts = validate_rel_path(rel).split("/")
    root.mkdir(parents=True, exist_ok=True)
    _walk(root, parts[:-1], create=True)
    return safe_repo_path(root, rel)
