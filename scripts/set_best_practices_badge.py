"""Puts the OpenSSF Best Practices badge into README.md once bestpractices.dev assigned a project id.

    python scripts/set_best_practices_badge.py 12345

Replaces the `<!-- AV:BESTPRACTICES <ID> -->` placeholder (or a badge for an earlier id) in
the second badge row. The id is the number in https://www.bestpractices.dev/projects/<id>.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

README = Path(__file__).resolve().parents[1] / "README.md"
PLACEHOLDER = re.compile(r"<!-- AV:BESTPRACTICES \S+ -->")
EXISTING = re.compile(r'<a href="https://www\.bestpractices\.dev/projects/\d+"><img src="https://img\.shields\.io/cii/level/\d+[^"]*" alt="OpenSSF Best Practices"></a>')


def badge(project_id: int) -> str:
    return (f'<a href="https://www.bestpractices.dev/projects/{project_id}"><img '
            f'src="https://img.shields.io/cii/level/{project_id}?style=flat-square&labelColor=1A1A1A" alt="OpenSSF Best Practices"></a>')


def apply(text: str, project_id: int) -> str:
    """Returns `text` with the badge for `project_id`; raises ValueError when neither the placeholder nor a badge exists."""
    new = badge(project_id)
    for pattern in (PLACEHOLDER, EXISTING):
        updated, count = pattern.subn(lambda _m: new, text, count=1)
        if count:
            return updated
    raise ValueError("README.md has neither the AV:BESTPRACTICES placeholder nor a Best Practices badge")


def main(argv: list[str]) -> int:
    if len(argv) != 1 or not argv[0].isdigit() or int(argv[0]) <= 0:
        print("usage: set_best_practices_badge.py <numeric project id>", file=sys.stderr)
        return 2
    text = README.read_bytes().decode("utf-8")
    try:
        updated = apply(text, int(argv[0]))
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    README.write_bytes(updated.encode("utf-8"))
    print(f"README.md now shows the Best Practices badge for project {argv[0]}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
