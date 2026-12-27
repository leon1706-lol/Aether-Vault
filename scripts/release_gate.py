"""The `gate` job's checks, factored out of release.yml so they're unit-testable
(tests/test_release_gate.py). Every publish job in release.yml depends on this script's
success; it is read-only by construction -- every check only reads state and exits
non-zero to block the release, never merges/approves/opens/pushes anything.

Usage: python scripts/release_gate.py --tag vX.Y.Z [--repo-root PATH] [--skip-gh-check]
                                        [--skip-tests] [--wait-timeout-minutes N] [--report PATH]
Exits 0 if every check passes, 1 (with a clear message naming which check failed) otherwise.

The required-checks-green check polls rather than checking once (default: up to 30min,
every 30s) -- a tag pushed right alongside its carrying commit routinely finds tests.yml
still `in_progress`; it fails immediately, without waiting out the rest of the timeout,
the moment any required check definitively fails.
"""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path


def check_perf_history_has_tag(repo_root: Path, version: str) -> tuple[bool, str]:
    """`development/perf-history.json` must have an entry whose `version` matches the
    release. Tolerant of the leading 'v' a git tag carries but a project version string
    never does (v1.3.0 tag -> "1.3.0" version)."""
    path = repo_root / "development" / "perf-history.json"
    if not path.exists():
        return False, f"{path} does not exist"
    try:
        history = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return False, f"{path} is not valid JSON: {exc}"
    bare = version.lstrip("v")
    versions = [e.get("version", "") for e in history.get("entries", [])]
    if any(v == bare or v == version or v.startswith(bare) for v in versions):
        return True, f"found a perf-history.json entry for version {bare}"
    return False, (
        f"no perf-history.json entry has version {bare!r} (found: {versions}) — run "
        "`python scripts/append_perf_history.py` before tagging (see VERSIONING.md's "
        "release checklist)"
    )


_RELEASE_HEADING = re.compile(r"^## v\d+\.\d+\.\d+ — \d{4}-\d{2}-\d{2} · Phase \d+$")


def check_changelog_latest_entry(repo_root: Path) -> tuple[bool, str]:
    """The newest entry of `development/CHANGELOG.md` (the first `## ` heading, newest first) must read
    `## vX.Y.Z — YYYY-MM-DD · Phase N` and carry a summary plus at least one `### ` section."""
    path = repo_root / "development" / "CHANGELOG.md"
    if not path.exists():
        return False, f"{path} does not exist"
    text = path.read_text(encoding="utf-8")
    headers = list(re.finditer(r"^## .+$", text, re.MULTILINE))
    if not headers:
        return False, f"{path} has no release entries at all"
    latest = headers[0]
    heading = latest.group().strip()
    if not _RELEASE_HEADING.match(heading):
        return False, f"the latest CHANGELOG entry ({heading!r}) must read '## vX.Y.Z — YYYY-MM-DD · Phase N'"
    body = text[latest.end(): headers[1].start() if len(headers) > 1 else len(text)]
    if "### " not in body:
        return False, f"the latest CHANGELOG entry ({heading}) has no '### Added/Changed/Fixed' section"
    return True, f"latest CHANGELOG entry ({heading}) is well-formed"


def check_benchmarks_captured_sha_is_an_ancestor(repo_root: Path, tag: str) -> tuple[bool, str]:
    """`development/BENCHMARKS.md`'s captured commit must be a real ancestor of (or equal
    to) the tag being released -- proving the numbers genuinely predate this release. A
    proxy for "current", not freshness by itself; see the stricter MINOR-release check below."""
    path = repo_root / "development" / "BENCHMARKS.md"
    if not path.exists():
        return False, f"{path} does not exist"
    text = path.read_text(encoding="utf-8")
    match = re.search(r"Aether-Vault @ `([0-9a-f]{7,40})`", text)
    if not match:
        return False, f"{path} has no '**Captured:** ..., Aether-Vault @ `<sha>`, ...' line"
    sha = match.group(1)
    result = subprocess.run(
        ["git", "merge-base", "--is-ancestor", sha, tag],
        cwd=repo_root, capture_output=True, text=True,
    )
    if result.returncode != 0:
        return False, (
            f"BENCHMARKS.md's captured commit {sha} is not an ancestor of {tag} ({result.stderr.strip()}) "
            "— re-run `av benchmark --markdown development/BENCHMARKS.md` against this release"
        )
    return True, f"BENCHMARKS.md's captured commit {sha} is an ancestor of {tag}"


def _parse_semver(tag: str) -> tuple[int, ...]:
    return tuple(int(p) for p in tag.lstrip("v").split(".") if p.isdigit())


def _previous_tag(repo_root: Path, tag: str) -> str | None:
    """Whatever was tagged right before this one. None when `tag` is the repo's first tag,
    which every freshness/sync check below treats as vacuously ok."""
    result = subprocess.run(
        ["git", "describe", "--tags", "--abbrev=0", f"{tag}^"],
        cwd=repo_root, capture_output=True, text=True,
    )
    return result.stdout.strip() if result.returncode == 0 else None


def _is_minor_or_above(repo_root: Path, tag: str) -> bool:
    prev = _previous_tag(repo_root, tag)
    if prev is None:
        return True
    return _parse_semver(tag)[:2] != _parse_semver(prev)[:2]


def check_benchmarks_fresh_on_minor(repo_root: Path, tag: str) -> tuple[bool, str]:
    """On a MINOR-or-above release, the ancestor check above isn't enough alone -- an
    ancient-but-still-ancestor sha passes it trivially. This additionally requires the
    captured commit to be strictly newer than the previous tag's own benchmarks, or an
    explicit `Benchmarks: unchanged` CHANGELOG attestation. PATCH-only releases are exempt."""
    if not _is_minor_or_above(repo_root, tag):
        return True, f"{tag} is PATCH-only (no MINOR/MAJOR change) — benchmark freshness not required"

    changelog_path = repo_root / "development" / "CHANGELOG.md"
    if changelog_path.exists() and "Benchmarks: unchanged" in changelog_path.read_text(encoding="utf-8").split("## ")[-1]:
        return True, "latest CHANGELOG entry explicitly attests 'Benchmarks: unchanged'"

    prev = _previous_tag(repo_root, tag)
    if prev is None:
        return True, f"{tag} has no previous tag to compare benchmark freshness against"

    bench_path = repo_root / "development" / "BENCHMARKS.md"
    if not bench_path.exists():
        return False, f"{bench_path} does not exist"
    match = re.search(r"Aether-Vault @ `([0-9a-f]{7,40})`", bench_path.read_text(encoding="utf-8"))
    if not match:
        return False, f"{bench_path} has no '**Captured:** ..., Aether-Vault @ `<sha>`, ...' line"
    sha = match.group(1)

    # Strictly newer than the PREVIOUS tag means: an ancestor of THIS tag (already
    # checked above), but NOT an ancestor of the previous one.
    result = subprocess.run(
        ["git", "merge-base", "--is-ancestor", sha, prev],
        cwd=repo_root, capture_output=True, text=True,
    )
    if result.returncode == 0:
        return False, (
            f"{tag} is a MINOR-or-above release but BENCHMARKS.md's captured commit {sha} "
            f"already predates the PREVIOUS tag ({prev}) — re-run `av benchmark --markdown "
            f"development/BENCHMARKS.md` for this release, or add an explicit "
            f"'Benchmarks: unchanged' line to this release's CHANGELOG entry if nothing "
            f"perf-relevant actually changed"
        )
    return True, f"BENCHMARKS.md's captured commit {sha} postdates the previous tag ({prev})"


def check_changelog_versioning_sync(repo_root: Path, tag: str) -> tuple[bool, str]:
    """Refuse a tag if CHANGELOG.md/VERSIONING.md are out of sync with it: the newest
    CHANGELOG entry's header must mention this release's version, and on a MINOR-or-above
    release VERSIONING.md must have a matching '## v<version> additive surfaces' section,
    keyed to the full tag version since this project has shipped additive surfaces under
    a patch-position version before."""
    changelog_path = repo_root / "development" / "CHANGELOG.md"
    if not changelog_path.exists():
        return False, f"{changelog_path} does not exist"
    text = changelog_path.read_text(encoding="utf-8")
    headers = list(re.finditer(r"^## .+$", text, re.MULTILINE))
    if not headers:
        return False, f"{changelog_path} has no release entries at all"
    latest_header = headers[0].group().strip()
    bare = tag.lstrip("v")
    if bare not in latest_header and tag not in latest_header:
        return False, (
            f"the latest CHANGELOG entry ({latest_header!r}) does not mention this "
            f"release's version ({bare!r}) — update its heading before tagging"
        )

    if _is_minor_or_above(repo_root, tag):
        versioning_path = repo_root / "VERSIONING.md"
        if not versioning_path.exists():
            return False, f"{versioning_path} does not exist"
        v_text = versioning_path.read_text(encoding="utf-8")
        if not re.search(rf"^## v{re.escape(bare)}\b", v_text, re.MULTILINE):
            return False, (
                f"{tag} is a MINOR-or-above release but VERSIONING.md has no "
                f"'## v{bare} additive surfaces' section — document the new surfaces "
                f"before tagging (see the existing v1.3.1/v1.3.2/v1.3.3 sections)"
            )
    return True, f"CHANGELOG mentions {tag}; VERSIONING.md documents it (if MINOR-or-above)"


def _fetch_required_contexts_live(repo: str, gh_token: str | None) -> list[str] | None:
    """The live `required_status_checks.contexts` list on `master`. Returns None (not an
    empty list, which would make the caller vacuously pass) on any failure, so the caller
    falls back to `.github/required-checks.txt`."""
    import urllib.error
    import urllib.request

    url = f"https://api.github.com/repos/{repo}/branches/master/protection/required_status_checks"
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json"})
    if gh_token:
        req.add_header("Authorization", f"Bearer {gh_token}")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, urllib.error.HTTPError):
        return None
    contexts = data.get("contexts")
    return contexts or None


def _required_contexts(repo_root: Path, repo: str, gh_token: str | None) -> tuple[list[str], str]:
    """Resolves the list of check-run names a release must see green for, live branch
    protection preferred, `.github/required-checks.txt` as the read-only fallback.
    Returns (contexts, source_description)."""
    live = _fetch_required_contexts_live(repo, gh_token)
    if live:
        return live, "live branch-protection required_status_checks"

    fallback_path = repo_root / ".github" / "required-checks.txt"
    if not fallback_path.exists():
        return [], f"neither the live branch-protection API nor {fallback_path} was available"
    lines = [
        line.strip() for line in fallback_path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    return lines, f"fallback file {fallback_path.relative_to(repo_root)} (live API unavailable)"


def _fetch_all_check_runs(repo: str, tag: str, gh_token: str | None) -> tuple[list[dict] | None, str | None]:
    """Paginated GET of every check-run for a commit. A commit that's had even one
    re-triggered workflow run easily carries 70+ check-runs (every matrix leg of every
    workflow), well past this endpoint's 30-per-page default -- an unpaginated GET
    silently truncates to the first page and reports real, green required contexts as
    "no check-run found" just because they landed on a later page (see Probleme.md: this
    cost several false gate failures before being caught). Returns (runs, None) or
    (None, error_message)."""
    import urllib.error
    import urllib.request

    runs: list[dict] = []
    url = f"https://api.github.com/repos/{repo}/commits/{tag}/check-runs?per_page=100"
    while url:
        req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json"})
        if gh_token:
            req.add_header("Authorization", f"Bearer {gh_token}")
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                link_header = resp.headers.get("Link", "")
        except urllib.error.URLError as exc:
            return None, f"could not query GitHub check-runs for {tag}: {exc}"
        runs.extend(data.get("check_runs", []))
        url = None
        for part in link_header.split(","):
            if 'rel="next"' in part:
                url = part.split(";")[0].strip().lstrip("<").rstrip(">")
    return runs, None


def _evaluate_required_checks(required: list[str], runs: list[dict], source: str,
                               tag: str) -> tuple[str, str]:
    """Pure (no network) classification of one snapshot of check-runs against the
    required list. Returns (state, detail) where state is 'green' (every required
    context completed successfully), 'failed' (at least one definitively did not --
    retrying won't help, so the caller should stop polling), or 'pending' (still waiting
    on something that hasn't finished yet, or hasn't registered a check-run at all --
    normal right after a fresh push, so the caller should keep polling)."""
    by_name: dict[str, list[dict]] = {}
    for r in runs:
        by_name.setdefault(r.get("name", ""), []).append(r)

    pending, failed = [], []
    for name in required:
        matches = by_name.get(name, [])
        if not matches:
            pending.append(f"{name}: no check-run found yet")
            continue
        # The MOST RECENT run of that name (a re-run replaces, not appends).
        latest = max(matches, key=lambda r: r.get("started_at") or "")
        if latest.get("status") == "completed" and latest.get("conclusion") == "success":
            continue
        elif latest.get("status") == "completed":
            failed.append(f"{name}: {latest.get('conclusion')}")
        else:
            pending.append(f"{name}: {latest.get('status')}")

    if failed:
        return "failed", (
            f"{len(failed)}/{len(required)} required check(s) failed for {tag} "
            f"(required-checks source: {source}): {'; '.join(failed)}"
        )
    if pending:
        return "pending", (
            f"{len(pending)}/{len(required)} required check(s) not yet green for {tag} "
            f"(required-checks source: {source}): {'; '.join(pending)}"
        )
    return "green", f"all {len(required)} required check-run(s) green for {tag} (required-checks source: {source})"


def check_required_checks_green(repo: str, tag: str, gh_token: str | None,
                                 repo_root: Path, timeout_seconds: int = 1800,
                                 poll_interval: int = 30, sleep_fn=None, fetch_fn=None) -> tuple[bool, str]:
    """Requires EVERY context the live (or fallback) required-checks list names to be
    green, not a name-substring guess (an earlier version filtered by "test" in the name
    and silently ignored several real CI jobs). Read-only (GET only).

    Waits and re-polls (default: every 30s, up to 30min) while checks are merely pending
    -- a tag pushed right after its carrying commit routinely finds `tests.yml` etc.
    still `in_progress`, and a single point-in-time check used to fail on that alone
    (Probleme.md). Fails immediately, without waiting out the rest of the timeout, the
    moment any required check definitively fails, since no amount of waiting fixes that.
    `sleep_fn`/`fetch_fn` are injection points for tests; production uses `time.sleep`
    and `_fetch_all_check_runs`.
    """
    import time as _time

    sleep_fn = sleep_fn or _time.sleep
    fetch_fn = fetch_fn or (lambda: _fetch_all_check_runs(repo, tag, gh_token))

    required, source = _required_contexts(repo_root, repo, gh_token)
    if not required:
        return False, f"could not resolve a required-checks list at all ({source})"

    deadline = _time.monotonic() + timeout_seconds
    detail = "never queried"
    while True:
        runs, err = fetch_fn()
        if err:
            return False, err
        state, detail = _evaluate_required_checks(required, runs, source, tag)
        if state in ("green", "failed"):
            return state == "green", detail
        if _time.monotonic() >= deadline:
            return False, f"timed out after {timeout_seconds}s waiting for required checks -- {detail}"
        sleep_fn(poll_interval)


def run_stack_free_suite(repo_root: Path) -> tuple[bool, str]:
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "tests/", "-q"],
        cwd=repo_root, capture_output=True, text=True,
    )
    tail = "\n".join(result.stdout.strip().splitlines()[-15:])
    if result.returncode == 0:
        return True, f"stack-free suite passed\n{tail}"
    return False, f"stack-free suite failed (exit {result.returncode})\n{tail}"


def write_report(report_path: Path, tag: str, checks: list[tuple[str, tuple[bool, str]]]) -> None:
    """The gate outcome as an artifact attached to the GitHub Release, not just a claim
    in a workflow log."""
    import datetime

    lines = [
        f"# Release gate report — {tag}",
        "",
        f"Generated: {datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}",
        "",
        "| Check | Result | Detail |",
        "|---|---|---|",
    ]
    overall_ok = True
    for name, (ok, detail) in checks:
        overall_ok = overall_ok and ok
        status = "✅ PASS" if ok else "❌ FAIL"
        # Table cells can't contain raw newlines or pipes.
        safe_detail = detail.replace("\n", "<br>").replace("|", "\\|")
        lines.append(f"| {name} | {status} | {safe_detail} |")
    lines.append("")
    lines.append(f"**Overall: {'PASSED' if overall_ok else 'FAILED'}**")
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def check_driver_release(repo_root: Path) -> tuple[bool, str]:
    """AV Driver has its own version. `packaging/aether-vault-driver/VERSION` must be a plain X.Y.Z, its CHANGELOG must have
    an entry for it, and the range AV Main requires (`aether-vault-driver>=A,<B`) must contain it, so that Main never reaches
    PyPI asking for a Driver that does not exist."""
    folder = repo_root / "packaging" / "aether-vault-driver"
    try:
        version = (folder / "VERSION").read_text(encoding="utf-8").strip()
        changelog = (folder / "CHANGELOG.md").read_text(encoding="utf-8")
        main_setup = (repo_root / "packaging" / "aether-vault" / "setup.py").read_text(encoding="utf-8")
    except OSError as error:
        return False, f"cannot read the Driver's release files: {error}"
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        return False, f"the Driver's VERSION ({version!r}) must be X.Y.Z"
    if not re.search(rf"^## {re.escape(version)}\b", changelog, re.MULTILINE):
        return False, f"packaging/aether-vault-driver/CHANGELOG.md has no '## {version}' entry"
    wanted = re.search(r"aether-vault-driver>=(\d+),<(\d+)", main_setup)
    if not wanted or not int(wanted.group(1)) <= int(version.split(".")[0]) < int(wanted.group(2)):
        return False, f"AV Main's requirement on aether-vault-driver does not allow {version}"
    return True, f"AV Driver {version} has a CHANGELOG entry and fits AV Main's requirement"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", required=True, help="The release tag being gated, e.g. v1.3.0")
    parser.add_argument("--repo", default="leon1706-lol/aether-vault", help="owner/repo for the GitHub API check")
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--gh-token", default=None, help="Token for the GitHub API check (falls back to $GITHUB_TOKEN)")
    parser.add_argument("--skip-gh-check", action="store_true",
                        help="Skip the tagged-commit-is-green GitHub API check (for local dry runs without network/token)")
    parser.add_argument("--wait-timeout-minutes", type=float, default=30,
                        help="How long the required-checks-green check polls before giving up on checks stuck "
                             "pending (default 30, covers tests.yml's ~20-25min typical run). Ignored with "
                             "--skip-gh-check. A required check that definitively fails still returns immediately, "
                             "regardless of this value.")
    parser.add_argument("--skip-tests", action="store_true",
                        help="Skip re-running the stack-free suite (it's what CI's own `test` job just ran — for a fast local dry run)")
    parser.add_argument("--report", type=Path, default=None,
                        help="Write a Markdown report of every check's outcome to this path")
    args = parser.parse_args()

    import os
    gh_token = args.gh_token or os.environ.get("GITHUB_TOKEN")

    checks: list[tuple[str, tuple[bool, str]]] = []
    if not args.skip_tests:
        checks.append(("stack-free suite", run_stack_free_suite(args.repo_root)))
    if not args.skip_gh_check:
        checks.append(("required checks green", check_required_checks_green(
            args.repo, args.tag, gh_token, args.repo_root,
            timeout_seconds=args.wait_timeout_minutes * 60,
        )))
    checks.append(("perf-history.json has this release", check_perf_history_has_tag(args.repo_root, args.tag)))
    checks.append(("BENCHMARKS.md captured sha is current", check_benchmarks_captured_sha_is_an_ancestor(args.repo_root, args.tag)))
    checks.append(("BENCHMARKS.md is fresh (MINOR-or-above releases)", check_benchmarks_fresh_on_minor(args.repo_root, args.tag)))
    checks.append(("CHANGELOG.md latest entry", check_changelog_latest_entry(args.repo_root)))
    checks.append(("CHANGELOG.md / VERSIONING.md are in sync with this tag", check_changelog_versioning_sync(args.repo_root, args.tag)))
    checks.append(("AV Driver release files", check_driver_release(args.repo_root)))

    failed = False
    for name, (ok, detail) in checks:
        status = "PASS" if ok else "FAIL"
        print(f"[{status}] {name}: {detail}")
        if not ok:
            failed = True

    if args.report:
        write_report(args.report, args.tag, checks)
        print(f"\nReport written to {args.report}")

    if failed:
        print("\nRelease gate FAILED — publish jobs will not run. Fix the above and re-tag.")
        return 1
    print("\nRelease gate PASSED.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
