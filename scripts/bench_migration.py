"""Migration cases for the regression gate, written in the shape `bench_gate.py` reads (every number: lower is better).

A Git source is made with `git fast-import`, then moved by the `av` given: seconds with full verification, the part of
that time spent checking, peak memory, and bytes stored per source byte. An `av` without `migrate sources` writes nothing, so
the gate passes against a base commit from before migration existed.

    python scripts/bench_migration.py --av av --commits 2000 --out migration.json
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def history(commits: int, files: int = 100, size: int = 4096) -> bytes:
    """A fast-import stream: every commit changes one file; files share half their content with their neighbours."""
    out: list[bytes] = []
    for number in range(commits):
        name = f"f{number % files:03}.bin"
        body = (bytes([number % files % 251]) * (size // 2) + number.to_bytes(8, "big") * (size // 16))
        message = f"c{number}".encode()
        out.append(b"commit refs/heads/main\ncommitter bench <bench@example.invalid> %d +0000\n" % (1_700_000_000 + number))
        out.append(b"data %d\n%s\n" % (len(message), message))
        out.append(b"M 100644 inline %s\ndata %d\n%s\n" % (name.encode(), len(body), body))
    return b"".join(out)


def make_source(folder: Path, commits: int) -> None:
    subprocess.run(["git", "init", "-q", "-b", "main", str(folder)], check=True)
    subprocess.run(["git", "-C", str(folder), "fast-import", "--quiet"], input=history(commits), check=True)
    subprocess.run(["git", "-C", str(folder), "reset", "-q", "--hard", "main"], check=True)


def make_folder(folder: Path, commits: int) -> int:
    """The same bytes as the history, one file per commit, for the adapter that has no history. Returns the bytes."""
    bodies = [part.split(b"\n", 2)[2][:-1] for part in history(commits).split(b"\nM 100644 inline ")[1:]]
    for number, body in enumerate(bodies):
        target = folder / f"d{number % 20:02}" / f"f{number}.bin"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(body)
    return sum(map(len, bodies))


def measure_folder(av: str, commits: int, work: Path) -> dict[str, float]:
    """The folder adapter beside Git: time, the part spent checking and bytes stored. Peak memory is not repeated,
    because the system reports only the largest of all child processes."""
    logical = make_folder(work / "source", commits)
    checked = timed(av, work / "source", work / "checked", "full")
    unchecked = timed(av, work / "source", work / "unchecked", "none")
    return {"run_seconds": round(checked, 3), "checking_share": round(max(checked - unchecked, 0.0) / checked, 3),
            "stored_per_source_byte": round(size_of(work / "checked" / ".av" / "objects") / logical, 4)}


def size_of(folder: Path) -> int:
    return sum(path.stat().st_size for path in folder.rglob("*") if path.is_file())


def timed(av: str, source: Path, into: Path, verify: str) -> float:
    env = {**os.environ, "AV_NO_DAEMON": "1", "AV_NO_UPDATE_CHECK": "1"}
    start = time.monotonic()
    subprocess.run([av, "migrate", str(source), "--into", str(into), "--yes", "--verify", verify], check=True, env=env,
                   stdout=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
    return time.monotonic() - start


def peak_mb() -> float | None:
    if os.name == "nt":
        return None
    import resource

    peak = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    return peak / (1024 * 1024 if sys.platform == "darwin" else 1024)


def measure(av: str, commits: int, work: Path) -> dict[str, float]:
    source = work / "source"
    source.parent.mkdir(parents=True, exist_ok=True)
    make_source(source, commits)
    checked = timed(av, source, work / "checked", "full")
    result = {"run_seconds": round(checked, 3)}
    memory = peak_mb()
    if memory:
        result["peak_mb"] = round(memory, 1)
    unchecked = timed(av, source, work / "unchecked", "none")
    result["checking_share"] = round(max(checked - unchecked, 0.0) / checked, 3)
    logical = sum(len(part) for part in history(commits).split(b"\nM 100644 inline ")[1:])
    result["stored_per_source_byte"] = round(size_of(work / "checked" / ".av" / "objects") / logical, 4)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--av", default="av")
    parser.add_argument("--commits", type=int, default=2000)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    found: dict[str, dict[str, float]] = {}
    # not `migrate --help`: releases before 1.16 have a `migrate` group too (moving to a new computer)
    if subprocess.run([args.av, "migrate", "sources", "--help"], capture_output=True).returncode == 0:
        with tempfile.TemporaryDirectory(prefix="bench-migration-", ignore_cleanup_errors=True) as work:
            found["migration"] = measure(args.av, args.commits, Path(work) / "git")
            found["migration_folder"] = measure_folder(args.av, args.commits, Path(work) / "folder")
    Path(args.out).write_text(json.dumps(found, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(found))
    return 0


if __name__ == "__main__":
    sys.exit(main())
