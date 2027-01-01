"""CI policy guards, stack-free so they run in the main `test` job on every push.

v1.3.0 made "no auto-merge, no unreviewed-PR privileges, no workflow pushing commits back" permanent. Phase 55 had also removed
Dependabot; Phase 79 (v1.9.0) reverses only that part on the owner's instruction (2026-12-08): `.github/dependabot.yml` is now
required and pinned to four ecosystems, while renovate configs, `pull_request_target`, auto-merge and push-back steps stay
banned. A bot may open update PRs; nothing in CI may merge one.
"""
import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
GITHUB_DIR = REPO_ROOT / ".github"
WORKFLOWS_DIR = GITHUB_DIR / "workflows"

# Config files that would re-introduce a dependency bot.
_FORBIDDEN_BOT_CONFIGS = ["dependabot.yaml", "renovate.json", "renovate.json5", ".renovaterc", ".renovaterc.json"]

# Substrings that, if found anywhere in a workflow file, indicate a dependency bot,
# auto-merge, or an unreviewed-PR-privilege trigger — case-insensitive.
_FORBIDDEN_SUBSTRINGS = [
    "renovate", "pull_request_target",
    "gh pr merge", "--auto", "mergify",
    "peter-evans/create-pull-request",
]

# The owner-approved exceptions: the weekly benchmark capture (2026-12-18) and the weekly lock compile (2026-12-31) may OPEN a
# review PR from a branch of their own.
_PR_OPENING_EXCEPTIONS = ("benchmarks.yml", "locks.yml")

# A workflow step that pushes commits back to the repo — the mechanism an auto-updating
# bot would use even without matching any of the substrings above.
_PUSH_BACK_PATTERNS = [
    re.compile(r"git\s+push\b"),
    re.compile(r"ad-m/github-push-action"),
    re.compile(r"stefanzweifel/git-auto-commit-action"),
]


def _all_workflow_files():
    if not WORKFLOWS_DIR.is_dir():
        return []
    return sorted(WORKFLOWS_DIR.glob("*.yml")) + sorted(WORKFLOWS_DIR.glob("*.yaml"))


class TestNoDependencyBotConfig:
    @pytest.mark.parametrize("name", _FORBIDDEN_BOT_CONFIGS)
    def test_bot_config_file_does_not_exist(self, name):
        assert not (GITHUB_DIR / name).exists(), (
            f".github/{name} exists — dependency bots were deliberately removed "
            f"(Phase 55, development/CHANGELOG.md); reintroducing one needs an explicit, "
            f"separate owner decision, not a silent config drop."
        )


class TestNoBotOrAutoMergeInWorkflows:
    @pytest.mark.parametrize("path", _all_workflow_files(), ids=lambda p: p.name)
    def test_workflow_has_no_forbidden_substring(self, path):
        text = path.read_text(encoding="utf-8").lower()
        allowed = ("peter-evans/create-pull-request",) if path.name in _PR_OPENING_EXCEPTIONS else ()
        hits = [s for s in _FORBIDDEN_SUBSTRINGS if s in text and s not in allowed]
        assert not hits, (
            f"{path.relative_to(REPO_ROOT)} contains forbidden substring(s) {hits} — "
            f"this repo's CI must never open, approve, or merge a PR on its own; every "
            f"check may only block a publish, per explicit owner instruction."
        )

    @pytest.mark.parametrize("path", _all_workflow_files(), ids=lambda p: p.name)
    def test_workflow_never_pushes_commits_back_to_the_repo(self, path):
        text = path.read_text(encoding="utf-8")
        hits = [p.pattern for p in _PUSH_BACK_PATTERNS if p.search(text)]
        assert not hits, (
            f"{path.relative_to(REPO_ROOT)} appears to push commits back to the repo "
            f"({hits}) — no workflow in this repo may do that; a release step that "
            f"commits generated data (e.g. perf-history.json) must be run locally by "
            f"the maintainer, not automated in CI."
        )


def test_the_release_install_check_runs_only_lite_commands():
    # It installs the Lite wheel alone, and only a tag runs it: a Main command there fails the release.
    from av_engine import editions

    text = (WORKFLOWS_DIR / "release.yml").read_text(encoding="utf-8")
    job = text[text.index("  verify-install:"):text.index("  verify-main-and-upgrade:")]
    used = set(re.findall(r'^\s*(?:\(?&\s*\$av|"\$AV")\s+([a-z][a-z-]*)', job, re.MULTILINE))
    assert used >= {"init", "add", "commit", "log"} and not used & set(editions.MAIN_COMMANDS), sorted(used)


def test_the_release_wiki_job_installs_what_the_wiki_script_imports():
    text = (WORKFLOWS_DIR / "release.yml").read_text(encoding="utf-8")
    job = text.split("name: Publish the wiki", 1)[1].split("\n  build-and-push-docker:", 1)[0]
    install = job.index("pip install --require-hashes -r requirements/ci/runtime.txt")
    assert install < job.index("scripts/build_wiki.py")


def test_the_release_keeps_update_files_on_when_it_has_the_signing_key():
    """`a && '' || b` always gives b, which switched the updater files off in every release."""
    text = (WORKFLOWS_DIR / "release.yml").read_text(encoding="utf-8")
    assert "outputs.enabled == 'true' && '' ||" not in text
    assert "outputs.enabled != 'true' && ' --config" in text
    assert "uploadUpdaterJson:" in text and "includeUpdaterJson" not in text


def test_at_least_one_workflow_file_exists():
    # A guard against this whole test module silently asserting nothing (an empty
    # parametrize list passes trivially) if .github/workflows/ ever went missing.
    assert _all_workflow_files(), "no workflow files found under .github/workflows/"


# Every third-party `uses:` reference must be pinned to a full commit SHA with a
# trailing `# vX.Y` comment, not a mutable tag or branch ref.
_ACTION_USES_RE = re.compile(r"^(\s*(?:-\s*)?uses:\s*)([^\s#]+)(.*)$", re.MULTILINE)
# A local composite action (`uses: ./.github/actions/x`) or a Docker image reference
# (`docker://...`) are exempt from the owner/repo@sha40 shape below.
_LOCAL_OR_DOCKER_ACTION_RE = re.compile(r"^\./|^docker://")
_SHA_PINNED_ACTION_RE = re.compile(r"^[\w.-]+/[\w.-]+(?:/[\w.-]+)*@[0-9a-f]{40}$")


def _iter_uses_lines(text: str):
    for match in _ACTION_USES_RE.finditer(text):
        ref = match.group(2)
        trailing_comment = match.group(3)
        yield ref, trailing_comment


class TestActionPinning:
    @pytest.mark.parametrize("path", _all_workflow_files(), ids=lambda p: p.name)
    def test_every_action_reference_is_sha_pinned(self, path):
        text = path.read_text(encoding="utf-8")
        offenders = []
        for ref, _comment in _iter_uses_lines(text):
            if _LOCAL_OR_DOCKER_ACTION_RE.match(ref):
                continue
            if not _SHA_PINNED_ACTION_RE.match(ref):
                offenders.append(ref)
        assert not offenders, (
            f"{path.relative_to(REPO_ROOT)} has non-SHA-pinned action reference(s): "
            f"{offenders} — every `uses:` must be `owner/repo@<40-hex-sha>`, never a "
            f"mutable tag (@v5) or branch (@release/v1); see the pinned entries in this "
            f"same file for the `# vX.Y` trailing-comment convention"
        )

    @pytest.mark.parametrize("path", _all_workflow_files(), ids=lambda p: p.name)
    def test_every_sha_pinned_action_names_its_version_in_a_comment(self, path):
        text = path.read_text(encoding="utf-8")
        unlabeled = []
        for ref, comment in _iter_uses_lines(text):
            if _LOCAL_OR_DOCKER_ACTION_RE.match(ref) or not _SHA_PINNED_ACTION_RE.match(ref):
                continue
            if "# v" not in comment and "#v" not in comment:
                unlabeled.append(ref)
        assert not unlabeled, (
            f"{path.relative_to(REPO_ROOT)} has SHA-pinned action(s) with no trailing "
            f"`# vX.Y` comment naming the human-readable version: {unlabeled} — a bare "
            f"40-hex SHA is unreadable in review; every pin must say which release it is"
        )

    @pytest.mark.parametrize("path", _all_workflow_files(), ids=lambda p: p.name)
    def test_no_container_image_is_unpinned_latest(self, path):
        text = path.read_text(encoding="utf-8")
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped.startswith("image:"):
                continue
            image_ref = stripped.split(":", 1)[1].strip().strip('"').strip("'")
            assert "@sha256:" in image_ref or re.search(r":[0-9]", image_ref), (
                f"{path.relative_to(REPO_ROOT)} has an unpinned `image:` reference "
                f"({image_ref!r}) — container images (job containers, service containers) "
                f"must be pinned by digest or a specific version tag, never a bare "
                f"repository name (which resolves to `:latest`)"
            )


def test_the_lock_workflow_only_proposes():
    head, propose = (WORKFLOWS_DIR / "locks.yml").read_text(encoding="utf-8").split("\n  propose:")
    assert "contents: write" not in head and "pull-requests: write" not in head and "create-pull-request" not in head
    assert re.search(r"peter-evans/create-pull-request@[0-9a-f]{40}", propose) and "branch: locks/update" in propose
    assert "compile_requirements.py" not in propose  # resolving runs package code: never with write rights


class TestBenchmarkPullRequestException:
    """The weekly benchmark workflow may open a PR, and only that: from a `bench/` branch, in its own job, never merging."""

    TEXT = (WORKFLOWS_DIR / "benchmarks.yml").read_text(encoding="utf-8")

    def test_only_the_approved_workflows_use_the_action(self):
        users = [p.name for p in _all_workflow_files() if "peter-evans/create-pull-request" in p.read_text(encoding="utf-8")]
        assert users == list(_PR_OPENING_EXCEPTIONS)

    def test_the_action_is_pinned_to_a_full_sha_in_its_own_job(self):
        assert re.search(r"peter-evans/create-pull-request@[0-9a-f]{40}", self.TEXT)
        propose = self.TEXT.split("\n  propose:")[1]
        assert "peter-evans/create-pull-request" in propose and "peter-evans/create-pull-request" not in self.TEXT.split("\n  propose:")[0]

    def test_it_targets_a_bench_branch_never_the_default_branch(self):
        assert re.search(r"branch: bench/update-", self.TEXT)
        assert not re.search(r"^\s*branch: (master|main)\s*$", self.TEXT, re.MULTILINE)

    def test_write_permissions_are_confined_to_the_propose_job(self):
        head, propose = self.TEXT.split("\n  propose:")
        assert "contents: write" not in head and "pull-requests: write" not in head
        assert "contents: write" in propose and "pull-requests: write" in propose

    def test_a_failed_regression_gate_still_proposes_the_tables(self):
        gate = self.TEXT.split("\n  gate:")[1].split("\n  propose:")[0]
        propose = self.TEXT.split("\n  propose:")[1]
        assert "bench_gate.py" in gate and "bench_gate.py" not in self.TEXT.split("\n  gate:")[0]
        assert "needs: [capture, gate]" in propose and "needs.capture.result == 'success'" in propose
        assert "needs.gate.result" in propose

    def test_nothing_in_the_workflow_merges_or_pushes(self):
        assert "gh pr merge" not in self.TEXT and "--auto" not in self.TEXT and not re.search(r"git\s+push\b", self.TEXT)
