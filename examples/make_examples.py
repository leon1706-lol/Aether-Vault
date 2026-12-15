#!/usr/bin/env python3
"""Regenerates the small example inputs under examples/ deterministically (fixed seeds, no downloads).

physics/  heat-equation fields: `ref.npz` is the exact solution, `pred.npz` a noisy surrogate of it (synthetic)
quant/    `returns.csv` and `features.csv`/`labels.csv`: seeded synthetic daily data (not market data)
"""
from __future__ import annotations

import csv
import math
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def physics() -> None:
    import numpy as np

    n, t_count = 33, 5
    x = np.linspace(0.0, 1.0, n)
    times = np.linspace(0.0, 0.1, t_count)
    exact = np.stack([np.exp(-(math.pi ** 2) * t) * np.sin(math.pi * x) for t in times])
    rng = np.random.default_rng(7)
    noisy = exact + rng.normal(0.0, 2e-3, exact.shape)
    valid = np.ones(exact.shape, dtype=bool)
    valid[:, 0] = valid[:, -1] = False
    members = exact[None] + rng.normal(0.0, 3e-3, (16, *exact.shape))
    np.savez(HERE / "physics" / "ref.npz", u=exact, valid=valid)
    np.savez(HERE / "physics" / "pred.npz", u=noisy)
    np.savez(HERE / "physics" / "ensemble.npz", u=members)
    np.savez(HERE / "physics" / "truth.npz", u=exact)


def quant() -> None:
    rng = random.Random(11)
    rows = []
    for day in range(504):
        signal = rng.gauss(0.0, 1.0)
        ret = 0.0004 + 0.002 * signal + rng.gauss(0.0, 0.01)
        rows.append((f"2022-{1 + day // 252:02d}-{1 + day % 28:02d}", day, ret, signal))
    with open(HERE / "quant" / "returns.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["day", "idx", "ret", "signal"])
        w.writerows((i, i, f"{r:.6f}", f"{s:.6f}") for _, i, r, s in rows)
    with open(HERE / "quant" / "features.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["t", "observed", "momentum"])
        w.writerows((i, i, f"{s:.6f}") for _, i, _, s in rows[:200])
    with open(HERE / "quant" / "labels.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["t", "label"])
        w.writerows((i, f"{r:.6f}") for _, i, r, _ in rows[:200])


if __name__ == "__main__":
    physics()
    quant()
    print("examples regenerated", file=sys.stderr)
