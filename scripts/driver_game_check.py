#!/usr/bin/env python3
"""Record what AV Driver takes while you play: runtime memory, its graphics memory and quiet mode.
Start it, then the game: `python scripts/driver_game_check.py --minutes 10`. It only reads."""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

from av_engine import quiet
from av_driver import api
from av_driver.errors import DriverError


def graphics_memory_mb(pid: int) -> float | None:
    """Graphics memory of one process as the card's tool reports it, or None where there is no such tool."""
    try:
        out = subprocess.run(["nvidia-smi", "--query-compute-apps=pid,used_memory", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    total = 0.0
    for line in out.splitlines():
        owner, _, used = line.partition(",")
        if owner.strip() == str(pid) and used.strip().isdigit():  # Windows reports [N/A] for some processes
            total += float(used)
    return total


def sample() -> dict:
    state = quiet.status()
    found = {"quiet": bool(state["active"]), "reasons": list(state["reasons"]), "running": False}
    try:
        info = api.runtime_info()
    except DriverError:
        return found
    return {**found, "running": True, "memory_mb": info["peak_memory_mb"], "cpu_seconds": info["cpu_seconds"],
            "graphics_mb": graphics_memory_mb(info["pid"]), "mounts": len(info["mounts"])}


def summarise(samples: list[dict], seconds: float) -> dict:
    running = [s for s in samples if s["running"]]
    graphics = [s["graphics_mb"] for s in running if s["graphics_mb"] is not None]
    return {
        "minutes": round(seconds / 60, 1), "samples": len(samples), "runtime_running": len(running),
        "peak_memory_mb": max((s["memory_mb"] or 0 for s in running), default=None),
        "peak_graphics_mb": max(graphics, default=None),
        "processor_seconds": round(running[-1]["cpu_seconds"] - running[0]["cpu_seconds"], 1) if running else None,
        "quiet_samples": sum(1 for s in samples if s["quiet"]),
        "quiet_reasons": sorted({r for s in samples for r in s["reasons"]}),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--minutes", type=float, default=10)
    parser.add_argument("--every", type=float, default=5)
    parser.add_argument("--save", default="driver-game-check.json")
    args = parser.parse_args(argv)
    started, samples = time.monotonic(), []
    print(f"Recording for {args.minutes:g} minutes. Start the game now; press Ctrl+C to stop early.")
    try:
        while True:
            samples.append(sample())
            if time.monotonic() - started >= args.minutes * 60:
                break
            time.sleep(args.every)
    except KeyboardInterrupt:
        pass
    result = summarise(samples, time.monotonic() - started)
    Path(args.save).write_text(json.dumps({"summary": result, "samples": samples}, indent=1), encoding="utf-8")
    print(json.dumps(result, indent=1))
    print(f"Saved to {args.save}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
