"""Runs the jobs, picks with `rules/tune`, and keeps the result in `tuning.json` with the machine it was measured on."""
from __future__ import annotations

import hashlib
import json
import tempfile
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from av_driver import driver_version
from av_driver.accel import probe
from av_driver.core import config as config_mod
from av_driver.core.files import atomic_write_json, driver_home, read_versioned
from av_driver.rules import tune
from av_driver.tune import jobs as jobs_mod

VERSION = 1


def fingerprint(facts: dict[str, Any]) -> str:
    """Changes when the processor, the graphics card, its driver or the Driver does: then tuning runs again."""
    gpu = facts.get("gpu") or {}
    key = [facts.get("cpu"), gpu.get("name"), gpu.get("driver"), driver_version()]
    return hashlib.sha256(json.dumps(key, sort_keys=True, default=str).encode()).hexdigest()[:16]


def run(jobs: Sequence[jobs_mod.Job], facts: dict[str, Any], measure: Callable[..., tuple[bool, int, int]] = jobs_mod.measure,
        cancelled: Callable[[], bool] = lambda: False) -> dict[str, Any]:
    choices: dict[str, Any] = {}
    for job in jobs:
        rows: list[tuple[bool, bool, int, int]] = []
        expected: bytes | None = None
        for candidate in job.candidates:
            if cancelled():
                return {"version": VERSION, "fingerprint": fingerprint(facts), "complete": False, "choices": choices}
            if candidate.usable and expected is None:
                expected = candidate.run()  # the simplest usable one is the reference
            passed, median, spread = measure(candidate, expected) if candidate.usable else (False, 0, 0)
            rows.append((passed, candidate.usable, median, spread))
        picked = tune.choose(rows)
        choices[job.name] = {
            "title": job.title,
            "choice": None if picked is None else job.candidates[picked].name,
            "reason": _reason(job, rows, picked),
            "candidates": [{"name": c.name, "passed": r[0], "usable": r[1], "mb_s": r[2], "spread": r[3]}
                           for c, r in zip(job.candidates, rows)]}
    return {"version": VERSION, "fingerprint": fingerprint(facts), "complete": True, "measured": time.time(), "choices": choices}


def _reason(job: jobs_mod.Job, rows: list[tuple[bool, bool, int, int]], picked: int | None) -> str:
    if picked is None:
        return "nothing passed its self-test; the built-in default is used"
    first = next(i for i, row in enumerate(rows) if row[0] and row[1])
    if picked == first:
        return f"{job.candidates[picked].name}: nothing was at least 5% faster beyond the measuring noise ({rows[picked][2]} MB/s)"
    return f"{job.candidates[picked].name}: {rows[picked][2]} MB/s against {rows[first][2]} MB/s for {job.candidates[first].name}"


def path() -> Path:
    return driver_home() / "tuning.json"


def load(facts: dict[str, Any] | None = None) -> dict[str, Any]:
    """The stored result; empty when there is none or (with `facts`) it was measured on a different machine."""
    data = read_versioned(path(), VERSION, {"version": VERSION, "choices": {}})
    if facts is not None and data.get("fingerprint") != fingerprint(facts):
        return {"version": VERSION, "choices": {}}
    return data


def choice(name: str, default: str) -> str:
    by_hand = config_mod.load()["settings"].get(f"tune.{name}", "auto")
    if by_hand != "auto":
        return str(by_hand)
    found = load().get("choices", {}).get(name, {}).get("choice")
    return found if isinstance(found, str) else default


def _card() -> Any:
    """An NVIDIA card with working kernels, to measure; None otherwise."""
    if probe.card("cuda")["kernels"]:
        return probe.open_card("cuda")
    return None


def tune_machine(facts: dict[str, Any], cancelled: Callable[[], bool] = lambda: False) -> dict[str, Any]:
    driver_home().mkdir(parents=True, exist_ok=True)
    card = _card()
    try:
        with tempfile.TemporaryDirectory(dir=driver_home()) as scratch:
            jobs = [jobs_mod.hashing(), jobs_mod.ungrouping(), jobs_mod.reading(Path(scratch))]
            if card is not None:
                jobs += [jobs_mod.checksums(card), jobs_mod.transfer(card)]
            result = run(jobs, facts, cancelled=cancelled)
    finally:
        if card is not None:
            card.close()
    atomic_write_json(path(), result)
    return result
