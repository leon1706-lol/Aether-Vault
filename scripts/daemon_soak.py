#!/usr/bin/env python
"""Daemon soak: keeps a real daemon busy for hours, samples its resident memory every minute, and checks that it
returns near its baseline once idle (the idle trim) and never grows without bound.

    python scripts/daemon_soak.py --hours 3 --out development/daemon-soak.json
    python scripts/daemon_soak.py --minutes 2 --interval 5 --trim-secs 3      # a short smoke run

Runs in a scratch repo outside the checkout. Exit 1 when the idle RSS ends above baseline + `--max-growth-mb`.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))


def soak(sample, workload, *, duration_s: float, interval_s: float, trim_wait_s: float, max_growth_mb: float,
         clock=time.monotonic, sleep=time.sleep) -> dict:
    """Runs `workload(i)` then `sample()` every `interval_s` for `duration_s`, then waits `trim_wait_s` idle and samples
    again. `sample()` returns the daemon's current RSS in MB (or None when unreadable)."""
    baseline = sample()
    series, start, i = [], clock(), 0
    while clock() - start < duration_s:
        workload(i)
        rss = sample()
        series.append({"t_s": round(clock() - start, 1), "rss_mb": rss})
        i += 1
        sleep(interval_s)
    sleep(trim_wait_s)
    idle = sample()
    values = [s["rss_mb"] for s in series if s["rss_mb"] is not None]
    ok = baseline is not None and idle is not None and idle <= baseline + max_growth_mb
    return {"baseline_mb": baseline, "idle_mb": idle, "peak_mb": max(values) if values else None,
            "samples": len(series), "max_growth_mb": max_growth_mb, "ok": ok, "series": series}


def _run_daemon_soak(args, av: str) -> dict:  # pragma: no cover - drives a real daemon for minutes to hours
    from av_engine import sysres

    root = Path(tempfile.mkdtemp(prefix="av-soak-"))
    repo = root / "repo"
    repo.mkdir()
    env = dict(os.environ, AV_DAEMON="0", AV_DAEMON_TRIM_SECS=str(args.trim_secs), NO_COLOR="1")
    env.pop("AV_NO_DAEMON", None)
    run = lambda *a: subprocess.run([av, *a], cwd=repo, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                      timeout=300)  # noqa: E731
    run("init", "--mode", "local", "--yes", "--no-repl")
    proc = subprocess.Popen([av, "daemon", "start", "--foreground"], cwd=repo, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    sampler = sysres.ChildRssSampler(proc, include_descendants=True)
    sampler.start()
    try:
        for _ in range(100):
            if '"running": true' in run("--output", "json", "daemon", "status").stdout:
                break
            time.sleep(0.2)

        def sample():
            sampler.sample()
            return sampler.current_mb

        def workload(i):
            (repo / f"f{i % 50}.txt").write_text(f"soak {i}\n" * 50)
            run("add", ".")
            if i % 5 == 0:
                run("commit", "-m", f"soak {i}", "--no-upload")
            run("status")

        return soak(sample, workload, duration_s=args.hours * 3600 + args.minutes * 60, interval_s=args.interval,
                    trim_wait_s=args.trim_secs + 10, max_growth_mb=args.max_growth_mb)
    finally:
        run("daemon", "stop")
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
        sampler.stop()
        shutil.rmtree(root, ignore_errors=True)


def main(argv: list[str] | None = None, runner=_run_daemon_soak) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--hours", type=float, default=0.0)
    ap.add_argument("--minutes", type=float, default=0.0)
    ap.add_argument("--interval", type=float, default=60.0, help="seconds between workload+sample steps")
    ap.add_argument("--trim-secs", type=float, default=30.0, help="AV_DAEMON_TRIM_SECS for the daemon under test")
    ap.add_argument("--max-growth-mb", type=float, default=40.0, help="allowed idle RSS above the baseline")
    ap.add_argument("--out", help="write the full result as JSON")
    ap.add_argument("--av", default=shutil.which("av") or "av")
    args = ap.parse_args(argv)
    if args.hours <= 0 and args.minutes <= 0:
        ap.error("give --hours or --minutes")
    result = runner(args, args.av)
    if args.out:
        Path(args.out).write_bytes((json.dumps(result, indent=1) + "\n").encode())
    print(f"baseline {result['baseline_mb']} MB, peak {result['peak_mb']} MB, idle {result['idle_mb']} MB "
          f"after {result['samples']} samples: {'ok' if result['ok'] else 'FAILED'}")
    return 0 if result["ok"] else 1


if __name__ == "__main__":  # pragma: no cover - script entry
    sys.exit(main())
