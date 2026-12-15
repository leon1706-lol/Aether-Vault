#!/usr/bin/env python3
"""Performance regression gate for the weekly benchmark capture.

Compares two `av benchmark --save-json` captures of the same commit against a baseline capture and fails only for a row
that is slower than the baseline by more than THRESHOLD in BOTH captures: one slow run is noise, two are a regression.

    python scripts/bench_gate.py BASELINE.json FIRST.json CONFIRM.json [--threshold 1.15]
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


def confirmed_regressions(baseline: dict, first: dict, confirm: dict, threshold: float = THRESHOLD) -> list[dict]:
    one, two = ratios(baseline, first), ratios(baseline, confirm)
    return [{"benchmark": b, "operation": o, "first": one[(b, o)], "confirm": two[(b, o)]}
            for (b, o) in sorted(one) if one[(b, o)] > threshold and two.get((b, o), 0.0) > threshold]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("baseline")
    parser.add_argument("first")
    parser.add_argument("confirm")
    parser.add_argument("--threshold", type=float, default=THRESHOLD)
    args = parser.parse_args(argv)
    load = lambda name: json.loads(Path(name).read_text(encoding="utf-8"))  # noqa: E731
    found = confirmed_regressions(load(args.baseline), load(args.first), load(args.confirm), args.threshold)
    for row in found:
        print(f"REGRESSION {row['benchmark']} / {row['operation']}: {row['first']:.2f}x then {row['confirm']:.2f}x the baseline")
    if not found:
        print(f"no row slower than {args.threshold:.2f}x the baseline in both captures")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
