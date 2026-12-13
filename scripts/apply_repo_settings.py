"""Applies the repository settings that raise the OpenSSF Scorecard and keep direct pushes working.

    python scripts/apply_repo_settings.py                  # dry run: print every GitHub API call
    python scripts/apply_repo_settings.py --apply          # create/update rulesets, enable security features
    python scripts/apply_repo_settings.py --apply --remove-classic   # also delete the classic branch protection

Needs an authenticated `gh` with admin rights on the repository. Rulesets are readable by Scorecard's
Branch-Protection check without an admin token, unlike classic protection.

- Ruleset `master-safety`: nobody (not even admins) can force-push or delete master or push a merge commit.
- Ruleset `master-checks`: the required status checks (`.github/required-checks.txt`), strict. The repository
  admin role may bypass it, so direct pushes keep working (checks cannot have run before a push).
- Private vulnerability reporting, Dependabot alerts and Dependabot security updates are switched on.

Remove the classic protection only after a direct push to master was confirmed to work under the rulesets;
`release_gate.py` then falls back to `required-checks.txt`.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REPO = "leon1706-lol/Aether-Vault"
ADMIN_ROLE_ID = 5  # GitHub's built-in "Repository admin" role

Runner = Callable[[Sequence[str], str | None], subprocess.CompletedProcess]


def _run(cmd: Sequence[str], stdin: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(list(cmd), input=stdin, capture_output=True, text=True)


def required_checks(path: Path | None = None) -> list[str]:
    path = path or ROOT / ".github" / "required-checks.txt"
    return [ln.strip() for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.lstrip().startswith("#")]


def rulesets(checks: list[str]) -> list[dict]:
    target = {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}}
    return [
        {
            "name": "master-safety", "target": "branch", "enforcement": "active", "conditions": target, "bypass_actors": [],
            "rules": [{"type": "deletion"}, {"type": "non_fast_forward"}, {"type": "required_linear_history"}],
        },
        {
            "name": "master-checks", "target": "branch", "enforcement": "active", "conditions": target,
            "bypass_actors": [{"actor_id": ADMIN_ROLE_ID, "actor_type": "RepositoryRole", "bypass_mode": "always"}],
            "rules": [{"type": "required_status_checks", "parameters": {
                "strict_required_status_checks_policy": True,
                "required_status_checks": [{"context": c} for c in checks]}}],
        },
    ]


def plan(repo: str, checks: list[str], existing: dict[str, int], remove_classic: bool) -> list[tuple[list[str], dict | None]]:
    """The ordered (gh api argv, JSON body) calls; existing rulesets (name -> id) are updated, not duplicated."""
    calls: list[tuple[list[str], dict | None]] = []
    for rs in rulesets(checks):
        if rs["name"] in existing:
            calls.append((["gh", "api", "-X", "PUT", f"repos/{repo}/rulesets/{existing[rs['name']]}", "--input", "-"], rs))
        else:
            calls.append((["gh", "api", "-X", "POST", f"repos/{repo}/rulesets", "--input", "-"], rs))
    for path in ("private-vulnerability-reporting", "vulnerability-alerts", "automated-security-fixes"):
        calls.append((["gh", "api", "-X", "PUT", f"repos/{repo}/{path}"], None))
    if remove_classic:
        calls.append((["gh", "api", "-X", "DELETE", f"repos/{repo}/branches/master/protection"], None))
    return calls


def existing_rulesets(repo: str, run: Runner) -> dict[str, int]:
    done = run(["gh", "api", f"repos/{repo}/rulesets"], None)
    if done.returncode != 0:
        raise RuntimeError(done.stderr.strip() or "could not list rulesets")
    return {r["name"]: r["id"] for r in json.loads(done.stdout or "[]")}


def main(argv: list[str] | None = None, run: Runner = _run) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--apply", action="store_true", help="execute the calls (default: print them)")
    parser.add_argument("--remove-classic", action="store_true", help="also delete the classic branch protection")
    parser.add_argument("--repo", default=DEFAULT_REPO)
    args = parser.parse_args(argv)
    checks = required_checks()
    if not checks:
        print("no required checks found", file=sys.stderr)
        return 1
    calls = plan(args.repo, checks, existing_rulesets(args.repo, run) if args.apply else {}, args.remove_classic)
    failed = 0
    for argv_, body in calls:
        print(("RUN  " if args.apply else "DRY  ") + " ".join(argv_) + (f"  # {body['name']}, {len(body['rules'])} rule(s)" if body else ""))
        if args.apply:
            done = run(argv_, json.dumps(body) if body else None)
            if done.returncode != 0:
                failed += 1
                print(f"FAIL {done.stderr.strip()}", file=sys.stderr)
    if not args.apply:
        print("dry run: pass --apply to execute", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
