#!/usr/bin/env python3
"""What GitHub has open for this repository: Dependabot pull requests, the three kinds of alerts and the workflows whose
last run on the default branch failed. Exit 1 while anything is open. Reads only; needs `gh`, signed in.

    python scripts/security_status.py [--branch master]
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys

ALERTS = (("Dependabot alerts", "dependabot"), ("code scanning alerts", "code-scanning"), ("secret scanning alerts", "secret-scanning"))
BAD = ("failure", "timed_out", "startup_failure")


def gh(*args: str) -> str:
    done = subprocess.run(["gh", *args], capture_output=True, text=True, encoding="utf-8")
    if done.returncode != 0:
        raise SystemExit(f"gh {' '.join(args[:2])} failed: {done.stderr.strip()[:500]}")
    return done.stdout


def lines_of(*args: str) -> list[str]:
    return [line for line in gh(*args).splitlines() if line.strip()]


def open_pull_requests() -> list[str]:
    return lines_of("pr", "list", "--state", "open", "--limit", "100", "--app", "dependabot", "--json", "number,title",
                    "--jq", r'.[] | "#\(.number) \(.title)"')


def open_alerts(kind: str) -> list[str]:
    return lines_of("api", f"repos/{{owner}}/{{repo}}/{kind}/alerts?state=open&per_page=100", "--paginate", "--jq",
                    r'.[] | "#\(.number) \(.security_advisory.summary // .rule.description // .secret_type)"')


def failed_workflows(branch: str) -> list[str]:
    """Workflows whose newest finished run on the branch did not pass."""
    runs = json.loads(gh("run", "list", "--branch", branch, "--limit", "200", "--status", "completed",
                         "--json", "workflowName,conclusion,createdAt"))
    newest: dict[str, str] = {}
    for run in sorted(runs, key=lambda r: r["createdAt"], reverse=True):
        if run["conclusion"] not in ("skipped", "cancelled"):
            newest.setdefault(run["workflowName"], run["conclusion"])
    return sorted(f"{name}: {result}" for name, result in newest.items() if result in BAD)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--branch", default="master")
    args = parser.parse_args(argv)
    sections = [("Dependabot pull requests", open_pull_requests())]
    sections += [(title, open_alerts(kind)) for title, kind in ALERTS]
    sections.append((f"failed workflows on {args.branch}", failed_workflows(args.branch)))
    for title, found in sections:
        print(f"{title}: {len(found)}")
        for line in found[:20]:
            print(f"  {line}")
        if len(found) > 20:
            print(f"  ... and {len(found) - 20} more")
    return 1 if any(found for _title, found in sections) else 0


if __name__ == "__main__":
    sys.exit(main())
