"""Fail unless every measured line is covered (AGENTS.md rule 6): `coverage json` output in, exit 1 on any missing line."""
from __future__ import annotations

import json
import sys


def missing_by_file(report: dict) -> dict[str, list[int]]:
    return {name: data["missing_lines"] for name, data in sorted(report["files"].items()) if data["missing_lines"]}


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: coverage_lines_gate.py coverage.json", file=sys.stderr)
        return 2
    with open(argv[1], encoding="utf-8") as handle:
        report = json.load(handle)
    missing = missing_by_file(report)
    totals = report["totals"]
    print(f"lines: {totals['covered_lines']}/{totals['num_statements']} covered, {sum(map(len, missing.values()))} missing")
    for name, lines in missing.items():
        print(f"  {name}: {', '.join(map(str, lines))}")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
