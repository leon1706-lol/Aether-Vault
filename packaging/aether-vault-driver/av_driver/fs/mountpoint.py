"""Where a mount may go: an empty, user-owned folder that is not a link, outside `.av` and outside the repository's own working
tree. A mount point that fails any of these is refused before anything is mounted."""
from __future__ import annotations

import os
import stat
import sys
from pathlib import Path


def _is_link(path: Path) -> bool:
    """A symbolic link, or on Windows a junction or any other reparse point."""
    try:
        info = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(info.st_mode):  # pragma: no cover - POSIX symlinks; Windows junctions take the branch below
        return True
    return bool(getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def _inside(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
    except ValueError:
        return False
    return True


def drive_letter(resolved: Path) -> bool:
    """A whole Windows drive, `Q:`: it has no parent folder and is made by the filesystem driver."""
    return sys.platform == "win32" and len(resolved.drive) == 2 and resolved == Path(resolved.anchor)


def prepare(path: str | os.PathLike[str]) -> bool:
    """Creates the folder of a mount point that is not there yet, which the filesystem drivers need. True when it did."""
    target = Path(os.path.abspath(path))
    if drive_letter(target) or target.is_dir():
        return False
    target.mkdir()
    return True


def problem(path: str | os.PathLike[str], repo_root: str | os.PathLike[str] | None = None) -> str | None:
    """Why `path` is not a good mount point, or None. `repo_root` is the working tree of the repository being mounted, when it is local."""
    if "\0" in str(path):
        return "a mount point cannot contain a NUL character"
    target = Path(path)
    for part in (target, *target.parents):
        if _is_link(part) and part != Path(part.anchor):
            return f"{part} is a link; mount points must be real folders"
    resolved = Path(os.path.abspath(target))
    if ".av" in resolved.parts:
        return "a mount point cannot be inside a repository's .av folder"
    if repo_root is not None:
        root = Path(os.path.abspath(repo_root))
        if _inside(resolved, root):
            return f"{resolved} is inside the working tree of the repository being mounted"
    if resolved.exists():
        if not resolved.is_dir():
            return f"{resolved} exists and is not a folder"
        if any(resolved.iterdir()):
            return f"{resolved} is not empty"
        if sys.platform != "win32" and os.stat(resolved).st_uid != os.getuid():  # pragma: no cover - POSIX ownership, tested on Linux CI
            return f"{resolved} belongs to another user"
    elif not resolved.parent.is_dir() and not drive_letter(resolved):
        return f"the folder {resolved.parent} does not exist"
    return None
