"""One definition of a safe repository-relative path, shared by the registry (commit trees) and
the CLI (`pathsafe`), so both reject the same names. Pure: no filesystem access and no
exceptions, just the reason a path is refused."""
from __future__ import annotations

import os
import re
from collections.abc import Sequence

MAX_PATH_LEN = 4096
MAX_COMPONENT_LEN = 255
MAX_DEPTH = 64

_DRIVE = re.compile(r"^[A-Za-z]:")
_WIN_RESERVED = re.compile(r"^(con|prn|aux|nul|com[0-9]|lpt[0-9])(\..*)?$", re.IGNORECASE)
_WIN_BAD_CHARS = re.compile(r'[<>:"|?*]')
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def rel_path_problem(rel: object, *, windows: bool | None = None, max_len: int = MAX_PATH_LEN,
                     max_depth: int = MAX_DEPTH, max_component: int = MAX_COMPONENT_LEN) -> str | None:
    """Why `rel` may not be used as a path inside a repository, or None when it may.

    `windows` forces the Windows-only rules (reserved device names, `:` streams, trailing dots) on
    or off; it defaults to the platform. The registry passes False: it refuses what is unsafe
    everywhere, and each client adds its own platform's rules."""
    win = os.name == "nt" if windows is None else windows
    if not isinstance(rel, str) or not rel:
        return "not a non-empty string"
    if len(rel) > max_len:
        return f"longer than {max_len} characters"
    if _CONTROL.search(rel):  # a pattern, not a loop: a mount checks every path of a large tree
        return "control or NUL character"
    if "\\" in rel:
        return "backslash separator"
    if rel.startswith("/") or _DRIVE.match(rel):
        return "absolute or drive-qualified"
    parts = rel.split("/")
    if len(parts) > max_depth:
        return f"deeper than {max_depth} levels"
    for part in parts:
        if part in ("", ".", ".."):
            return "empty, '.' or '..' component"
        if len(part) * 4 > max_component and len(part.encode("utf-8", "surrogatepass")) > max_component:  # 4 bytes a character at most
            return f"component longer than {max_component} bytes"
        if win and (_WIN_BAD_CHARS.search(part) or part[-1] in " ." or _WIN_RESERVED.match(part)):
            return "not a valid Windows file name"
    if parts[0].lower() == ".av":
        return "inside the repository's own .av directory"
    return None


def case_twins(paths: Sequence[str]) -> list[tuple[str, str]]:
    """`(path, earlier spelling)` for every path with a folder or file name already written differently: fine on
    Linux, one file on Windows and macOS. Proven in `formal/AetherVaultFormal/ImportPath.lean`."""
    seen: dict[str, str] = {}
    twins: list[tuple[str, str]] = []
    for path in paths:
        parts = path.split("/")
        for end in range(1, len(parts) + 1):
            prefix = "/".join(parts[:end])
            other = seen.setdefault(prefix.casefold(), prefix)
            if other != prefix:
                twins.append((path, other))
                break
    return twins
