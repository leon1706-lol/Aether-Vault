"""Why was reading this file slow: the time spent waiting, fetching and checking, against the time the program itself took."""
from __future__ import annotations

from typing import Any

from av_sdk.storage import FileEntry

PAUSE = 30.0  # a longer gap between two reads is the program doing nothing with the file, not working through it
SLOWEST = 5
NOTICEABLE = 0.1  # seconds of the Driver's own time on a file, below which there is nothing to explain
ADVICE = {
    "network": "warm the files before the job starts: av driver cache warm",
    "decompressing": "compressed objects are unpacked on first use; warm them once, later reads are direct",
    "disk": "the cache disk limits the speed; a faster disk for the cache helps",
    "waiting": "other transfers were in the way; raise the workers limit or warm before the job",
    "checking": "checking hashes dominates; 'av driver hardware --tune' picks the fastest way on this PC",
    "program": "the program spends more time between reads than the Driver spends answering them",
    "nothing": "nothing was slow: the Driver spent under a tenth of a second on this file, or every part came from the cache",
}


class FileTimes:
    """Kept per file of a mount while it is mounted: two clock readings per read."""

    def __init__(self) -> None:
        self.reads = 0
        self.bytes = 0
        self.serving = 0.0
        self.between = 0.0
        self._last_end: float | None = None

    def note(self, started: float, ended: float, count: int) -> None:
        self.reads += 1
        self.bytes += count
        self.serving += ended - started
        if self._last_end is not None and 0 < started - self._last_end < PAUSE:
            self.between += started - self._last_end
        self._last_end = ended


def explain(entry: FileEntry, times: FileTimes | None, transfers: list[dict[str, Any]], remote: bool) -> dict[str, Any]:
    """`transfers` are the engine's records of the parts it had to fetch."""
    digests = {piece.digest for piece in entry.pieces}
    mine = [t for t in transfers if t["digest"] in digests]
    spent: dict[str, float] = {}
    for transfer in mine:
        source = "network" if remote else "decompressing" if transfer["compressed"] else "disk"
        for cause, seconds in (("waiting", transfer["waited"]), (source, transfer["fetching"]), ("checking", transfer["checking"])):
            spent[cause] = spent.get(cause, 0.0) + seconds
    if times is not None:
        spent["program"] = times.between
    cause = max(spent, key=lambda k: spent[k]) if mine or (times is not None and times.between > times.serving) else "nothing"
    if cause != "program" and sum(seconds for name, seconds in spent.items() if name != "program") < NOTICEABLE:
        cause = "nothing"
    return {"file": entry.path, "reads": times.reads if times else 0, "bytes": times.bytes if times else 0,
            "serving_seconds": round(times.serving, 4) if times else 0.0,
            "seconds": {k: round(v, 4) for k, v in sorted(spent.items())}, "fetched_parts": len(mine),
            "slowest": sorted(mine, key=lambda t: -(t["waited"] + t["fetching"] + t["checking"]))[:SLOWEST],
            "cause": cause, "advice": ADVICE[cause]}
