"""Names that only differ in upper and lower case: fine on Linux, one file on Windows and macOS. Proven in
`formal/AetherVaultFormal/ImportPath.lean`."""
from __future__ import annotations

from collections.abc import Sequence


def case_twins(paths: Sequence[str]) -> list[tuple[str, str]]:
    """`(path, earlier spelling)` for every path with a folder or file name already written differently."""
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
