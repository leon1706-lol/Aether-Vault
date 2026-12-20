#!/usr/bin/env python3
"""Performance regression gate for the weekly benchmark capture.

The base commit and the candidate are captured alternately (base, candidate, base, candidate) on the same runner, so a
slower machine slows both. A row fails only when the candidate is slower than the base by more than THRESHOLD in BOTH
pairs: one slow run is noise, two are a regression.

    python scripts/bench_gate.py BASE1.json CANDIDATE1.json BASE2.json CANDIDATE2.json [--threshold 1.15]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

THRESHOLD = 1.15


def ratios(baseline: dict, capture: dict) -> dict[tuple[str, str], float]:
    """Slowdown per (benchmark, operation) where both captures have a positive number."""
    out: dict[tuple[str, str], float] = {}
    for benchmark, operations in capture.items():
        for operation, value in operations.items():
            prior = baseline.get(benchmark, {}).get(operation)
            if isinstance(value, (int, float)) and isinstance(prior, (int, float)) and prior > 0:
                out[(benchmark, operation)] = value / prior
    return out


def confirmed_regressions(base1: dict, first: dict, base2: dict, confirm: dict,
                          threshold: float = THRESHOLD) -> list[dict]:
    one, two = ratios(base1, first), ratios(base2, confirm)
    return [{"benchmark": b, "operation": o, "first": one[(b, o)], "confirm": two[(b, o)]}
            for (b, o) in sorted(one) if one[(b, o)] > threshold and two.get((b, o), 0.0) > threshold]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("base1")
    parser.add_argument("candidate1")
    parser.add_argument("base2")
    parser.add_argument("candidate2")
    parser.add_argument("--threshold", type=float, default=THRESHOLD)
    args = parser.parse_args(argv)
    load = lambda name: json.loads(Path(name).read_text(encoding="utf-8"))  # noqa: E731
    found = confirmed_regressions(load(args.base1), load(args.candidate1), load(args.base2), load(args.candidate2),
                                  args.threshold)
    for row in found:
        print(f"REGRESSION {row['benchmark']} / {row['operation']}: {row['first']:.2f}x then {row['confirm']:.2f}x the base commit")
    if not found:
        print(f"no row slower than {args.threshold:.2f}x the base commit in both pairs")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
