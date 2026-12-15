#!/usr/bin/env python
"""Memory gate: fails when a fresh `rss_scoreboard.py` capture exceeds the per-scenario budgets in
`development/memory-budgets.json`.

    python scripts/rss_scoreboard.py --out-json fresh.json --scenarios status_cold,add_small_files,commit --runs 1
    python scripts/memory_gate.py --scoreboard fresh.json
    python scripts/memory_gate.py --write-budgets development/memory-scoreboard-v1.6.3.json   # refresh the budgets

A budget is the baseline peak times `factor` plus `slack_mb`: generous on purpose, so it catches a leak or a doubled
buffer, not run-to-run noise or a different OS's accounting.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUDGETS = ROOT / "development" / "memory-budgets.json"
SCHEMA = "memory-budgets-1.0"


def make_budgets(baseline: dict, factor: float = 2.0, slack_mb: float = 32.0) -> dict:
    scenarios = {name: round(row["peak_rss_mb"] * factor + slack_mb, 1)
                 for name, row in baseline["scenarios"].items() if row.get("peak_rss_mb") is not None}
    return {"schema": SCHEMA, "from_label": baseline.get("label", ""), "factor": factor, "slack_mb": slack_mb,
            "scenarios": scenarios}


def evaluate(scoreboard: dict, budgets: dict) -> tuple[list[str], list[str]]:
    """`(failures, missing)`: scenarios over budget, and budgeted scenarios the capture did not measure."""
    failures, missing = [], []
    for name, ceiling in sorted(budgets["scenarios"].items()):
        row = scoreboard["scenarios"].get(name)
        peak = None if row is None else row.get("peak_rss_mb")
        if peak is None:
            missing.append(name)
        elif peak > ceiling:
            failures.append(f"{name}: peak {peak} MB exceeds its {ceiling} MB budget")
    return failures, missing


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scoreboard", help="a fresh rss-scoreboard-1.0 capture to check")
    ap.add_argument("--budgets", default=str(BUDGETS))
    ap.add_argument("--write-budgets", metavar="BASELINE", help="derive the budgets file from this baseline capture")
    ap.add_argument("--factor", type=float, default=2.0)
    ap.add_argument("--slack-mb", type=float, default=32.0)
    args = ap.parse_args(argv)
    if args.write_budgets:
        baseline = json.loads(Path(args.write_budgets).read_text(encoding="utf-8"))
        Path(args.budgets).write_bytes((json.dumps(make_budgets(baseline, args.factor, args.slack_mb), indent=1) + "\n").encode())
        print(f"wrote {args.budgets}")
        return 0
    if not args.scoreboard:
        ap.error("--scoreboard or --write-budgets is required")
    budgets = json.loads(Path(args.budgets).read_text(encoding="utf-8"))
    failures, missing = evaluate(json.loads(Path(args.scoreboard).read_text(encoding="utf-8")), budgets)
    for name in missing:
        print(f"not measured: {name}")
    for line in failures:
        print(f"FAIL {line}", file=sys.stderr)
    if failures:
        return 1
    print(f"memory gate: {len(budgets['scenarios']) - len(missing)} scenario(s) within budget")
    return 0


if __name__ == "__main__":  # pragma: no cover - script entry
    sys.exit(main())
