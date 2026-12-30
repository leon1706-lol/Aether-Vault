"""Learned loading: which parts a workload reads, remembered on this PC only, and fetched ahead the next time, also for a
newer version of the same files (matched by path and tensor name). Off unless switched on."""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from av_driver.core.files import atomic_write_json, driver_home, read_versioned
from av_driver.rules import replay
from av_sdk.storage import FileEntry, Snapshot

VERSION = 1
RUNS = 5
MAX_PARTS = 50_000
JUDGED_FROM = 10  # too few predictions say nothing about whether they help
_LOCK = threading.Lock()


def path() -> Path:
    return driver_home() / "learn.json"


def load() -> dict[str, Any]:
    data = read_versioned(path(), VERSION, {"version": VERSION, "on": False, "workloads": {}})
    data.setdefault("on", False)
    data.setdefault("workloads", {})
    return data


def set_on(on: bool) -> dict[str, Any]:
    with _LOCK:
        data = load()
        data["on"] = on
        data.pop("off_reason", None)
        atomic_write_json(path(), data)
    return status()


def clear() -> dict[str, Any]:
    with _LOCK:
        data = load()
        data["workloads"] = {}
        atomic_write_json(path(), data)
    return status()


def status() -> dict[str, Any]:
    data = load()
    return {"on": bool(data["on"]), "off_reason": data.get("off_reason"), "workloads": len(data["workloads"]),
            "parts": sum(len(run) for runs in data["workloads"].values() for run in runs)}


def key_of(path_: str, index: int, name: str) -> str:
    return f"{path_}|{name or f'#{index}'}"


def parts_of(snapshot: Snapshot) -> dict[str, tuple[str, int]]:
    """key -> (digest, size) of every part of the version."""
    return {key_of(entry.path, index, piece.name): (piece.digest, piece.size)
            for entry in snapshot.files.values() for index, piece in enumerate(entry.pieces)}


class Trace:
    """The parts one mount's programs read, each once, in the order they were first read."""

    def __init__(self) -> None:
        self._seen: dict[str, None] = {}
        self._lock = threading.Lock()

    def note(self, entry: FileEntry, index: int) -> None:
        key = key_of(entry.path, index, entry.pieces[index].name)
        with self._lock:
            if len(self._seen) < MAX_PARTS:
                self._seen.setdefault(key, None)

    def parts(self) -> list[str]:
        with self._lock:
            return list(self._seen)


def plan(workload: str, snapshot: Snapshot, budget: int) -> tuple[list[str], dict[str, int]]:
    """(predicted parts, digest -> size to fetch ahead); nothing while learning is off."""
    data = load()
    if not data["on"] or not data["workloads"].get(workload):  # nothing learned: the file list is not walked
        return [], {}
    parts = parts_of(snapshot)
    predicted = replay.predict(data["workloads"].get(workload, []), {k: size for k, (_d, size) in parts.items()}, budget)
    return predicted, {parts[key][0]: parts[key][1] for key in predicted}


def record(workload: str, read: list[str], predicted: list[str]) -> None:
    """Remembers one run, and switches learning off when what it fetched ahead mostly went unread."""
    with _LOCK:
        data = load()
        if not data["on"] or not read:
            return
        data["workloads"][workload] = (data["workloads"].get(workload, []) + [read])[-RUNS:]
        used = len(set(read) & set(predicted))
        if len(predicted) >= JUDGED_FROM and not replay.still_useful(used, len(predicted)):
            data["on"] = False
            data["off_reason"] = f"only {used} of {len(predicted)} parts fetched ahead were read"
        atomic_write_json(path(), data)
