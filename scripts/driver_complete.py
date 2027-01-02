#!/usr/bin/env python3
"""Is the AV Driver phase really complete? Fails while a ledger row is open, while a finished work package names a
path that is gone, while the Driver code carries an unfinished marker, or when the private part of the plan has
leaked into this repository. It is the last gate of Phase 86 and runs in `meta-guards`."""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import driver_ledger  # noqa: E402

CODE_DIRS = ("packaging/aether-vault-driver", "tests/driver", "python/av_sdk/storage.py", "python/av_cli/driver_frame.py",
             "python/av_areas/system/command/driver",
             "python/av_areas/system/command/fs.py")
UNFINISHED = re.compile(r"\b(TODO|FIXME|XXX)\b|raise NotImplementedError|pytest\.mark\.skip\(\s*\)|@pytest\.mark\.skip\s*$")
# Built from pieces so that this file does not contain what it looks for.
PRIVATE = ("avfs_" + "full", "kmod-" + "full", "LAWYER-" + "NOTES")


def unfinished_markers(root: Path = ROOT) -> list[str]:
    found = []
    for rel in CODE_DIRS:
        base = root / rel
        files = [base] if base.is_file() else sorted(base.rglob("*")) if base.is_dir() else []
        for path in files:
            if path.suffix not in (".py", ".cpp", ".h", ".hpp", ".cu", ".rs", ".ts", ".tsx") or not path.is_file():
                continue
            if path.name.endswith(("_pb2.py", "_pb2_grpc.py")):  # written by protoc, not by hand
                continue
            for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").split("\n"), 1):
                if UNFINISHED.search(line):
                    found.append(f"{path.relative_to(root).as_posix()}:{number}: {line.strip()[:80]}")
    return found


def private_leaks(root: Path = ROOT) -> list[str]:
    """Tracked files that mention the private kernel module work."""
    try:
        names = subprocess.run(["git", "ls-files"], cwd=root, capture_output=True, text=True, check=True).stdout.split("\n")
    except (OSError, subprocess.CalledProcessError):
        return []
    found = []
    for name in names:
        path = root / name
        if not name or not path.is_file() or path.stat().st_size > 5_000_000:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        found += [f"{name}: mentions {word}" for word in PRIVATE if word in text]
    return found


def problems(root: Path = ROOT, ledger_path: Path | None = None) -> list[str]:
    ledger_path = ledger_path or root / "development" / "driver-ledger.json"
    if not ledger_path.is_file():
        return [f"{ledger_path.relative_to(root).as_posix() if ledger_path.is_relative_to(root) else ledger_path} does not exist"]
    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    return driver_ledger.check(ledger, root) + unfinished_markers(root) + private_leaks(root)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Is a phase complete by its ledger?")
    parser.add_argument("--ledger", type=Path, help="another phase's ledger (default: development/driver-ledger.json)")
    args = parser.parse_args([] if argv is None else argv)
    found = problems(ledger_path=args.ledger.resolve()) if args.ledger else problems()
    print("\n".join(found) if found else ("AV Driver phase complete" if not args.ledger else f"{args.ledger.name}: complete"))
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
