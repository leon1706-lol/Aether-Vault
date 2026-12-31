#!/usr/bin/env python3
"""Fails when a Driver benchmark is clearly worse than one of the base commit, run on the same machine.

    python scripts/driver_bench_compare.py BASE.json CANDIDATE.json [--also BASE2.json CANDIDATE2.json ...] [--tolerance 0.3]
The files come from `av driver benchmark --save-json`. Shared runners are noisy, so only clear losses count, and further
rounds (run in turns: candidate, base, candidate, base) are compared by their medians."""
from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path

# name -> (path into the result, True when more is better)
MEASURES = {"mount time": (("mount_ms", "median"), False),
            "warm mount, one large file": (("throughput_mb_s", "large", "mount_warm", "median"), True),
            "empty-cache mount, one large file": (("throughput_mb_s", "large", "mount_cold", "median"), True),
            "warm mount, safetensors file": (("throughput_mb_s", "model", "mount_warm", "median"), True),
            "av version, Driver idle": (("idle_av_ms", "version", "median"), False),
            "av status, Driver idle": (("idle_av_ms", "status", "median"), False),
            "processor time per GB served": (("runtime", "cpu_s_per_gb"), False),
            "peak memory of the Driver": (("runtime", "peak_memory_mb"), False)}
# what varies little between runs on one machine is held tighter than the rest
TOLERANCES = {"processor time per GB served": 0.15, "peak memory of the Driver": 0.15}


def value(result: dict, path: tuple[str, ...]) -> float | None:
    found: object = result
    for key in path:
        if not isinstance(found, dict) or key not in found:
            return None
        found = found[key]
    return float(found) if isinstance(found, (int, float)) else None


def middle(results: list[dict]) -> dict:
    """One result holding, for every measure, the median of those that measured it."""
    merged: dict = {}
    for path, _higher in MEASURES.values():
        found = [v for v in (value(result, path) for result in results) if v is not None and v > 0]
        if found:
            node = merged
            for key in path[:-1]:
                node = node.setdefault(key, {})
            node[path[-1]] = statistics.median(found)
    return merged


def compare(base: dict, candidate: dict, tolerance: float) -> tuple[list[str], list[str]]:
    """(one line per measure, the measures that got worse by more than `tolerance`)."""
    lines, worse = [], []
    for name, (path, higher) in MEASURES.items():
        before, after = value(base, path), value(candidate, path)
        if before is None or after is None or before <= 0 or after <= 0:
            lines.append(f"{name}: not measured")
            continue
        loss = before / after - 1 if higher else after / before - 1
        lines.append(f"{name}: {before:g} -> {after:g}")
        if loss > min(tolerance, TOLERANCES.get(name, tolerance)):
            worse.append(name)
    return lines, worse


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("base", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--also", type=Path, nargs=2, action="append", default=[], metavar=("BASE", "CANDIDATE"))
    parser.add_argument("--tolerance", type=float, default=0.3)
    args = parser.parse_args(argv)
    rounds = [(args.base, args.candidate), *args.also]
    base, candidate = (middle([json.loads(pair[side].read_text(encoding="utf-8")) for pair in rounds]) for side in (0, 1))
    lines, worse = compare(base, candidate, args.tolerance)
    print("\n".join(lines))
    if worse:
        print(f"worse than allowed ({args.tolerance:.0%}, processor time and memory 15%): {', '.join(worse)}")
    return 1 if worse else 0


if __name__ == "__main__":
    raise SystemExit(main())
