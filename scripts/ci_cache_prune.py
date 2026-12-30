"""Delete Actions cache entries nobody uses: not read for a week, or left by a pull request that is closed.

Usage: python scripts/ci_cache_prune.py [--dry-run]   (needs `gh` with `actions: write`)
Only cache entries are deleted, never artifacts or images.
"""
import argparse
import datetime
import json
import re
import subprocess

UNUSED = datetime.timedelta(days=7)
PULL = re.compile(r"^refs/pull/(\d+)/")


def stale(caches, open_pulls, now):
    """The entries to delete, from GitHub's `actions_caches` list and the numbers of the open pull requests."""
    for entry in caches:
        pull = PULL.match(entry["ref"])
        used = datetime.datetime.fromisoformat(entry["last_accessed_at"].replace("Z", "+00:00"))
        if now - used > UNUSED or (pull and int(pull[1]) not in open_pulls):
            yield entry


def gh(*args):
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True, encoding="utf-8").stdout


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    caches = [json.loads(line) for line in gh("api", "--paginate", "repos/{owner}/{repo}/actions/caches?per_page=100",
                                              "--jq", ".actions_caches[]").splitlines() if line.strip()]
    open_pulls = {p["number"] for p in json.loads(gh("pr", "list", "--state", "open", "--limit", "200", "--json", "number"))}
    old = list(stale(caches, open_pulls, datetime.datetime.now(datetime.timezone.utc)))
    for entry in old:
        if not args.dry_run:
            gh("api", "-X", "DELETE", f"repos/{{owner}}/{{repo}}/actions/caches/{entry['id']}")
    size = sum(e["size_in_bytes"] for e in old) / 1e9
    print(f"{'would delete' if args.dry_run else 'deleted'} {len(old)} of {len(caches)} entries, {size:.1f} GB")


if __name__ == "__main__":
    main()
