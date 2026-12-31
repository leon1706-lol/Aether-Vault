#!/usr/bin/env python3
"""Fails when any lock file holds a package with a known hole of medium severity or worse, or when an exception in
osv-scanner.toml has run out. Every lock is scanned, not only what one job happens to install.

    python scripts/check_advisories.py [--scanner osv-scanner]
"""
from __future__ import annotations

import argparse
import datetime
import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "osv-scanner.toml"
LOCKS = re.compile(r"(^|/)(package-lock\.json|Cargo\.lock)$|^requirements/(ci|lock)/[^/]+\.txt$|^requirements/(docs|fuzz)\.txt$")
LOWEST = 4.0  # CVSS: where "medium" starts


def lock_files(root: Path = ROOT) -> list[str]:
    listed = subprocess.run(["git", "ls-files"], cwd=root, check=True, capture_output=True, text=True).stdout.splitlines()
    return sorted(name for name in listed if LOCKS.search(name) and (root / name).is_file())


def scan(scanner: str, files: list[str], root: Path = ROOT) -> dict:
    command = [scanner, "scan", "source", f"--config={CONFIG}", "--format=json"]
    for name in files:
        # a lock not called requirements*.txt has to be told what it is
        command += ["-L", f"requirements.txt:{name}" if name.endswith(".txt") else name]
    done = subprocess.run(command, cwd=root, capture_output=True, text=True, encoding="utf-8")
    if done.returncode not in (0, 1):  # 1 is "found something"; anything else means nothing was checked
        raise SystemExit(f"the scanner failed ({done.returncode}): {done.stderr.strip()[-2000:]}")
    return json.loads(done.stdout)


def severity(text: str) -> float | None:
    try:
        return float(text)
    except ValueError:
        return None


def findings(report: dict) -> list[str]:
    """One line per package and advisory that counts. A severity nobody gave counts."""
    lines = set()
    for result in report.get("results") or []:
        where = result["source"]["path"].replace("\\", "/")
        for package in result.get("packages") or []:
            name, version = package["package"]["name"], package["package"].get("version", "?")
            for group in package.get("groups") or []:
                score = severity(group.get("max_severity") or "")
                if score is None or score >= LOWEST:
                    lines.add(f"{name} {version}: {group['ids'][0]} (severity {group.get('max_severity') or 'unknown'}) in {where}")
    return sorted(lines)


def expired(config: Path, today: datetime.date) -> list[str]:
    entries = tomllib.loads(config.read_text(encoding="utf-8")).get("IgnoredVulns", [])
    problems = []
    for entry in entries:
        until = entry.get("ignoreUntil")
        if not isinstance(until, datetime.date) or not str(entry.get("reason", "")).strip():
            problems.append(f"{entry.get('id', '?')}: an exception needs a reason and an end date")
        elif (until.date() if isinstance(until, datetime.datetime) else until) <= today:
            problems.append(f"{entry['id']}: the exception ended on {until}; look for a fixed release again")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--scanner", default="osv-scanner")
    args = parser.parse_args(argv)
    files = lock_files()
    problems = expired(CONFIG, datetime.date.today()) + findings(scan(args.scanner, files))
    for line in problems:
        print(f"::error::{line}")
    print(f"{len(files)} lock files scanned, {len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
