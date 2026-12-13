"""Attaches a provenance bundle (`aether-vault-<tag>.intoto.jsonl`) to existing GitHub releases.

    python scripts/backfill_attestations.py              # dry run: show what would be uploaded
    python scripts/backfill_attestations.py --apply      # download, verify, upload
    python scripts/backfill_attestations.py --limit 3 --repo owner/name

Releases made before `release.yml` attached its bundle have attestations in GitHub's store but no
`*.intoto.jsonl` asset, which OpenSSF Scorecard's Signed-Releases check looks for. For each of the
latest releases this downloads the sdist, fetches its attestation bundle with `gh attestation
download`, verifies the sdist against it, and uploads the bundle. A release with no attestation or
that already has the asset is skipped. Needs an authenticated `gh` with release write access.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path

DEFAULT_REPO = "leon1706-lol/Aether-Vault"
Runner = Callable[[Sequence[str], Path], subprocess.CompletedProcess]


def _run(cmd: Sequence[str], cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(list(cmd), cwd=cwd, capture_output=True, text=True)


def bundle_name(tag: str) -> str:
    return f"aether-vault-{tag}.intoto.jsonl"


def list_releases(repo: str, limit: int, run: Runner, cwd: Path) -> list[dict]:
    done = run(["gh", "release", "list", "--repo", repo, "--limit", str(limit), "--json", "tagName"], cwd)
    if done.returncode != 0:
        raise RuntimeError(done.stderr.strip() or "gh release list failed")
    out = []
    for entry in json.loads(done.stdout):
        view = run(["gh", "release", "view", entry["tagName"], "--repo", repo, "--json", "assets"], cwd)
        if view.returncode != 0:
            raise RuntimeError(view.stderr.strip() or f"gh release view {entry['tagName']} failed")
        out.append({"tag": entry["tagName"], "assets": [a["name"] for a in json.loads(view.stdout)["assets"]]})
    return out


def backfill_one(release: dict, repo: str, apply: bool, run: Runner, workdir: Path) -> str:
    """Returns one of: has-bundle, no-sdist, no-attestation, would-upload, uploaded, verify-failed."""
    tag, assets = release["tag"], release["assets"]
    if any(a.endswith(".intoto.jsonl") for a in assets):
        return "has-bundle"
    sdist = next((a for a in assets if a.endswith(".tar.gz")), None)
    if sdist is None:
        return "no-sdist"
    if not apply:
        return "would-upload"
    if run(["gh", "release", "download", tag, "--repo", repo, "--pattern", sdist], workdir).returncode != 0:
        return "no-sdist"
    if run(["gh", "attestation", "download", sdist, "--repo", repo], workdir).returncode != 0:
        return "no-attestation"
    bundles = sorted(workdir.glob("sha256:*.jsonl")) or sorted(workdir.glob("sha256-*.jsonl"))
    if not bundles:
        return "no-attestation"
    target = workdir / bundle_name(tag)
    target.write_bytes(bundles[0].read_bytes())
    if run(["gh", "attestation", "verify", sdist, "--repo", repo, "--bundle", target.name], workdir).returncode != 0:
        return "verify-failed"
    if run(["gh", "release", "upload", tag, target.name, "--repo", repo], workdir).returncode != 0:
        return "verify-failed"
    return "uploaded"


def main(argv: list[str] | None = None, run: Runner = _run) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--apply", action="store_true", help="actually upload (default: dry run)")
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--repo", default=DEFAULT_REPO)
    args = parser.parse_args(argv)
    failures = 0
    with tempfile.TemporaryDirectory() as tmp:
        for release in list_releases(args.repo, args.limit, run, Path(tmp)):
            work = Path(tmp) / release["tag"]
            work.mkdir()
            result = backfill_one(release, args.repo, args.apply, run, work)
            failures += result == "verify-failed"
            print(f"{release['tag']}: {result}")
    if not args.apply:
        print("dry run: pass --apply to upload", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
