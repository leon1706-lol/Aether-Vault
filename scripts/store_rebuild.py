#!/usr/bin/env python3
"""Whether a wheel built from a plugin's source holds the same files as the one on PyPI.

    python scripts/store_rebuild.py PUBLISHED.whl REBUILT.whl

Contents are compared, not the archive's bytes: time stamps differ between two builds. `RECORD` and `WHEEL` name the
build and are left out. Exit 1 and the differing names when they are not the same."""
from __future__ import annotations

import hashlib
import sys
import zipfile


def contents(wheel: str) -> dict[str, str]:
    with zipfile.ZipFile(wheel) as archive:
        return {name: hashlib.sha256(archive.read(name)).hexdigest() for name in archive.namelist()
                if not name.endswith(("/", ".dist-info/RECORD", ".dist-info/WHEEL"))}


def main(argv: list[str] | None = None) -> int:
    published, rebuilt = (contents(path) for path in (sys.argv[1:] if argv is None else argv))
    differing = sorted(name for name in {*published, *rebuilt} if published.get(name) != rebuilt.get(name))
    for name in differing:
        print(f"differs: {name}")
    return 1 if differing else 0


if __name__ == "__main__":
    raise SystemExit(main())
