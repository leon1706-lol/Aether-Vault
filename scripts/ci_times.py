"""Where a CI run's time goes: wall time, job minutes, setup share, most jobs at once and the last jobs to start.

Usage: python scripts/ci_times.py RUN_ID [RUN_ID ...]
Reads the jobs through `gh`; skipped jobs do not count.
"""
import argparse
import datetime
import json
import re
import statistics
import subprocess

# Steps that prepare a job rather than test anything.
SETUP = re.compile(r"^(set up|post |complete job|initialize containers|stop containers|checkout|run actions/|install|build|cache|upload|download|restore|save)", re.I)


def _time(value):
    return datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))


def _seconds(item):
    return (_time(item["completed_at"]) - _time(item["started_at"])).total_seconds()


def summarise(jobs):
    """The numbers of one run from its job list (GitHub's `jobs` answer)."""
    ran = [j for j in jobs if j.get("conclusion") != "skipped" and j.get("started_at") and j.get("completed_at")]
    if not ran:
        return None
    first = min(_time(j["started_at"]) for j in ran)  # a job's `created_at` can be later than its start
    last = max(_time(j["completed_at"]) for j in ran)
    changes = sorted([(_time(j["started_at"]), 1) for j in ran] + [(_time(j["completed_at"]), -1) for j in ran])
    now = most = 0
    for _, step in changes:
        now += step
        most = max(most, now)
    total = sum(_seconds(j) for j in ran)
    setup = sum(_seconds(s) for j in ran for s in j.get("steps", [])
                if s.get("started_at") and s.get("completed_at") and SETUP.match(s["name"]))
    late = sorted(ran, key=lambda j: _time(j["started_at"]))[-5:]
    return {
        "jobs": len(ran),
        "wall_min": (last - first).total_seconds() / 60,
        "job_min": total / 60,
        "setup_min": setup / 60,
        "most_at_once": most,
        "last_starters": [(j["name"], (_time(j["started_at"]) - first).total_seconds() / 60) for j in reversed(late)],
    }


def jobs_of(run_id):
    lines = subprocess.run(["gh", "api", "--paginate", f"repos/{{owner}}/{{repo}}/actions/runs/{run_id}/jobs?per_page=30",
                            "--jq", ".jobs[]"], check=True, capture_output=True, text=True, encoding="utf-8").stdout
    return [json.loads(line) for line in lines.splitlines() if line.strip()]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", nargs="+", metavar="RUN_ID")
    args = parser.parse_args(argv)
    found = []
    print("| Run | Jobs | Wall, min | Job minutes | Setup, min | Setup share | Most at once |")
    print("|---|---|---|---|---|---|---|")
    notes = []
    for run_id in args.runs:
        s = summarise(jobs_of(run_id))
        if s is None:
            print(f"| {run_id} | 0 | - | - | - | - | - |")
            continue
        found.append(s)
        print(f"| {run_id} | {s['jobs']} | {s['wall_min']:.0f} | {s['job_min']:.0f} | {s['setup_min']:.0f} | "
              f"{100 * s['setup_min'] / s['job_min']:.0f}% | {s['most_at_once']} |")
        notes.append(f"{run_id}, last to start: " + ", ".join(f"{n} ({m:.0f} min)" for n, m in s["last_starters"]))
    if found:
        print(f"\nMedian: wall {statistics.median(s['wall_min'] for s in found):.0f} min, "
              f"{statistics.median(s['job_min'] for s in found):.0f} job minutes.")
    print("\n" + "\n".join(notes))


if __name__ == "__main__":
    main()
