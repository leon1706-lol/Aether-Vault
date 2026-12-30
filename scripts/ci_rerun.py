#!/usr/bin/env python3
"""Start the failed jobs of a run again, once, when GitHub had no machine for one of them.

Usage: python scripts/ci_rerun.py OWNER/REPO RUN_ID        needs `gh` signed in (GH_TOKEN in CI)
Only for a run's first attempt, and only while its branch or tag still points at the commit it ran on:
a rerun of an older commit would cancel the newer run.
"""
import json
import subprocess
import sys

NO_MACHINE = "was not acquired by Runner"


def gh(*args: str):
    out = subprocess.run(["gh", "api", *args], check=True, capture_output=True, text=True, encoding="utf-8").stdout
    return json.loads(out) if out.strip() else None


def reason_to_leave(run: dict, head: str) -> str:
    if run["run_attempt"] != 1:
        return "already run again once"
    if run["conclusion"] == "success":
        return "nothing failed"
    if head != run["head_sha"]:
        return "the branch or tag has moved on"
    return ""


def jobs_without_machine(repo: str, run_id: str) -> list[str]:
    found, page = [], 1
    while True:
        jobs = gh(f"repos/{repo}/actions/runs/{run_id}/jobs?per_page=30&page={page}")["jobs"]
        for job in jobs:
            if job["conclusion"] in ("failure", "cancelled") and any(
                    NO_MACHINE in note["message"] for note in gh(f"repos/{repo}/check-runs/{job['id']}/annotations")):
                found.append(job["name"])
        if len(jobs) < 30:
            return found
        page += 1


def main(argv=None) -> int:
    repo, run_id = sys.argv[1:] if argv is None else argv
    run = gh(f"repos/{repo}/actions/runs/{run_id}")
    leave = reason_to_leave(run, gh(f"repos/{repo}/commits/{run['head_branch']}")["sha"])
    if not leave:
        starved = jobs_without_machine(repo, run_id)
        if starved:
            gh("-X", "POST", f"repos/{repo}/actions/runs/{run_id}/rerun-failed-jobs")
            print(f"Running the failed jobs again; no machine for: {', '.join(starved)}")
            return 0
        leave = "every failed job had a machine"
    print(f"Left as it is: {leave}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
