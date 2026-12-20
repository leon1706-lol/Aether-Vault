"""OpenSSF Best Practices (passing level) answers: the single source for `.bestpractices.json`
and `docs/operations/best-practices.md`.

    python scripts/best_practices.py --write    # regenerate both files
    python scripts/best_practices.py --check    # exit 1 when either is stale

bestpractices.dev pre-fills its form from `.bestpractices.json`. A status of "?" means "owner
decides" and is ignored by the site. `floss_license*` stay Unmet while the license is PolyForm
Noncommercial; never flip them without a license change.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = "https://github.com/leon1706-lol/Aether-Vault"
BLOB = f"{REPO}/blob/master"
SITE = "https://leon1706-lol.github.io/Aether-Vault"

PROJECT = {
    "name": "Aether-Vault",
    "description": "Version control for ML artifacts (models, datasets) with a C++ hashing core, a deduplicating registry and agent-first JSON contracts.",
    "homepage_url": SITE + "/",
    "repo_url": REPO,
    "license": "PolyForm-Noncommercial-1.0.0",
}

MET, UNMET, NA, ASK = "Met", "Unmet", "N/A", "?"

# id -> (status, justification). Order follows criteria.yml (passing level).
ANSWERS: dict[str, tuple[str, str]] = {
    "description_good": (MET, f"The README opens with what the project is and does: {REPO}#readme"),
    "interact": (MET, f"Contribution, bug reporting and discussion happen in public GitHub issues and pull requests; the process is in {BLOB}/CONTRIBUTING.md"),
    "contribution": (MET, f"{BLOB}/CONTRIBUTING.md covers setup, conventions, the wrap-up checklist and the PR template."),
    "contribution_requirements": (MET, f"{BLOB}/CONTRIBUTING.md#contribution-requirements lists tests, lint and coding-convention requirements."),
    "floss_license": (UNMET, "The project uses the PolyForm Noncommercial License 1.0.0, which is source-available but not an OSI-approved FLOSS license. This is a deliberate owner decision."),
    "floss_license_osi": (UNMET, "PolyForm Noncommercial 1.0.0 is not OSI-approved (see floss_license)."),
    "license_location": (MET, f"{BLOB}/LICENSE at the repository root (also LICENSING.md and REUSE.toml)."),
    "documentation_basics": (MET, f"The documentation site covers install, first repo, concepts and guides: {SITE}/docs/"),
    "documentation_interface": (MET, f"Generated CLI, HTTP API, SDK, JSON-schema and exit-code reference: {SITE}/docs/reference/cli/"),
    "sites_https": (MET, f"Project site {SITE}/, repository, PyPI and GHCR are all served over HTTPS."),
    "discussion": (MET, f"GitHub issues and pull requests: searchable, URL-addressable, no proprietary client needed: {REPO}/issues"),
    "english": (MET, "Documentation, issues and code comments are in English; bug reports in English are accepted and answered."),
    "maintained": (MET, f"Actively developed with regular tagged releases: {REPO}/releases"),
    "repo_public": (MET, f"Public git repository: {REPO}"),
    "repo_track": (MET, "git tracks every change with author and date."),
    "repo_interim": (MET, "Development happens on the public master branch; interim work is visible before each release."),
    "repo_distributed": (MET, "git is distributed."),
    "version_unique": (MET, f"Every release has a unique SemVer tag (vX.Y.Z): {REPO}/tags"),
    "version_semver": (MET, f"SemVer per compatibility surface, documented in {BLOB}/VERSIONING.md"),
    "version_tags": (MET, f"Each release is a git tag v*.*.* that triggers release.yml: {REPO}/tags"),
    "release_notes": (MET, f"Human-readable release notes in {BLOB}/development/CHANGELOG.md and on each GitHub release: {REPO}/releases"),
    "release_notes_vulns": (MET, f"Every release that fixes a publicly known vulnerability says so with its advisory id (policy in {BLOB}/SECURITY.md); releases without such a line fixed none."),
    "report_process": (MET, f"{BLOB}/CONTRIBUTING.md#where-to-ask-questions: bugs go to GitHub issues using the templates."),
    "report_tracker": (MET, f"GitHub issue tracker: {REPO}/issues"),
    "report_responses": (MET, "Reports are acknowledged within 14 days (CONTRIBUTING.md); the public tracker shows the responses."),
    "enhancement_responses": (MET, "Enhancement requests are answered with accept, defer or decline and a reason (CONTRIBUTING.md)."),
    "report_archive": (MET, f"The public issue tracker is the archive: {REPO}/issues?q=is%3Aissue"),
    "vulnerability_report_process": (MET, f"{BLOB}/SECURITY.md#reporting-a-vulnerability"),
    "vulnerability_report_private": (MET, f"GitHub private vulnerability reporting is the channel: {BLOB}/SECURITY.md#reporting-a-vulnerability"),
    "vulnerability_report_response": (MET, "Initial response within 72 hours, always under 14 days (SECURITY.md)."),
    "build": (MET, "pip install builds the C++ core via setup.py/pybind11 (CMakeLists.txt for standalone builds); CI builds on Linux, macOS and Windows."),
    "build_common_tools": (MET, "Standard tools only: pip, setuptools, pybind11, CMake, npm."),
    "build_floss_tools": (MET, "Built with FLOSS tools: Python, GCC/Clang, CMake, setuptools, npm (MSVC is used only as one of several supported Windows compilers)."),
    "test": (MET, f"pytest suite plus Vitest, Playwright, Hypothesis, fuzzing and Lean-checked differential tests: {BLOB}/tests/README.md"),
    "test_invocation": (MET, "Standard invocation: `pytest tests/ -q` (or `av test`); `cd webui && npm test` for the web UI."),
    "test_most": (MET, f"Line and branch coverage is measured in CI (combined across platforms, gated at 93%; web UI and C++ core at 100%): {SITE}/coverage/"),
    "test_continuous_integration": (MET, f"GitHub Actions runs the suite on every push and pull request: {BLOB}/.github/workflows/tests.yml"),
    "test_policy": (MET, f"{BLOB}/CONTRIBUTING.md#contribution-requirements: new functionality must come with tests."),
    "tests_are_added": (MET, f"Every phase in {BLOB}/development/CHANGELOG.md lands with its tests; CI blocks merges that fail the suite."),
    "tests_documented_added": (MET, f"The PR template and CONTRIBUTING.md require tests for every touched surface: {BLOB}/.github/PULL_REQUEST_TEMPLATE.md"),
    "warnings": (MET, "ruff (pyflakes, bugbear), mypy --strict, eslint, and -Wall -Wextra on the C++ build."),
    "warnings_fixed": (MET, "CI fails on ruff, mypy and eslint findings; compiler warnings are reviewed per release."),
    "warnings_strict": (MET, "mypy strict mode, eslint --max-warnings 0, and the C++ core builds with -Wall -Wextra."),
    "know_secure_design": (ASK, "Owner statement required: principal developer's knowledge of secure design (see docs/operations/best-practices.md for suggested text)."),
    "know_common_errors": (ASK, "Owner statement required: principal developer's knowledge of common vulnerability classes (see docs/operations/best-practices.md for suggested text)."),
    "crypto_published": (MET, "Only published, peer-reviewed algorithms: SHA-256, HMAC-SHA256, ed25519, TLS (terminated in front of the server)."),
    "crypto_call": (MET, "Cryptography is delegated to hashlib/hmac/secrets and the `cryptography`, authlib and pyjwt libraries; the only in-house primitive is the C++ SHA-256 used for hashing speed, checked against hashlib in tests."),
    "crypto_floss": (MET, "All cryptographic code is FLOSS (stdlib, cryptography, authlib, pyjwt)."),
    "crypto_keylength": (MET, "ed25519 (about 128-bit security), SHA-256, HMAC-SHA256, and 256-bit random tokens meet NIST minimums through 2030."),
    "crypto_working": (MET, "No broken algorithms (no MD5, SHA-1, RC4, DES) are used for security purposes."),
    "crypto_weaknesses": (MET, "Only current algorithms; no algorithm with serious known weaknesses is used."),
    "crypto_pfs": (NA, "The project does not implement key agreement; transport security is TLS terminated by the operator's reverse proxy (SECURITY.md hardening recommendations)."),
    "crypto_password_storage": (NA, "No user-chosen passwords are stored: authentication uses random 256-bit bearer tokens (stored as SHA-256 digests) and SSO (OIDC/SAML); there is nothing to brute-force."),
    "crypto_random": (MET, "All keys, tokens and nonces come from the `secrets` module (os.urandom)."),
    "delivery_mitm": (MET, "Releases are delivered over HTTPS (PyPI, GHCR, GitHub) with build-provenance attestations and an SBOM (SECURITY.md)."),
    "delivery_unsigned": (MET, "No hash is retrieved over plain HTTP; downloads use HTTPS and verifiable attestations."),
    "vulnerabilities_fixed_60_days": (MET, "No known unpatched vulnerability older than 60 days; Dependabot and osv-scanner track advisories and exceptions are listed in osv-scanner.toml."),
    "vulnerabilities_critical_fixed": (MET, "Critical vulnerabilities are fixed ahead of everything else (SECURITY.md fix timeline)."),
    "no_leaked_credentials": (MET, "Secrets are never committed: .env and key material are git-ignored, and CI runs gitleaks on every push (security.yml)."),
    "static_analysis": (MET, "CodeQL, Semgrep, Bandit, ruff and mypy run in CI: .github/workflows/codeql.yml and security.yml."),
    "static_analysis_common_vulnerabilities": (MET, "CodeQL and Semgrep rule sets target common vulnerability classes (injection, path traversal, unsafe deserialization)."),
    "static_analysis_fixed": (MET, "Medium and higher findings are triaged and fixed; the security tab tracks open alerts."),
    "static_analysis_often": (MET, "Static analysis runs on every push, every pull request and on a schedule."),
    "dynamic_analysis": (MET, "Atheris and libFuzzer fuzzing, AddressSanitizer/UBSan/TSan builds, Hypothesis property tests: .github/workflows/fuzz.yml, tests.yml."),
    "dynamic_analysis_unsafe": (MET, "The only memory-unsafe code is the C++ core, which is fuzzed with libFuzzer and run under ASan, UBSan and TSan in CI."),
    "dynamic_analysis_enable_assertions": (MET, "Tests run with assertions enabled (pytest assert rewriting, Hypothesis, sanitizer builds)."),
    "dynamic_analysis_fixed": (MET, "Fuzzer and sanitizer findings fail CI and are fixed before release."),
}

OWNER_TEXT = {
    "know_secure_design": "I know the secure-design principles (least privilege, economy of mechanism, fail-safe defaults, complete mediation, input validation, defense in depth) and apply them here: scoped tokens, tenant row-level security, an allowlisted daemon IPC, offline-safe queues and a written threat model (development/threat-model.md).",
    "know_common_errors": "I know the common vulnerability classes (injection, path traversal, XSS, CSRF, unsafe deserialization, SSRF, weak crypto, credential leakage) and the project has tests, fuzz targets and CodeQL/Semgrep rules for each.",
}


def build_json() -> dict:
    data: dict = dict(PROJECT)
    for key, (status, why) in ANSWERS.items():
        data[f"{key}_status"] = status
        data[f"{key}_justification"] = why
    return data


def build_doc() -> str:
    lines = [
        "# OpenSSF Best Practices answers",
        "",
        "Generated by `python scripts/best_practices.py --write`; the source of truth is that script. "
        "[`.bestpractices.json`](https://github.com/leon1706-lol/Aether-Vault/blob/master/.bestpractices.json) "
        "carries the same answers so bestpractices.dev can pre-fill its form.",
        "",
        "**Status:** the project cannot reach the passing badge while it is licensed under PolyForm Noncommercial: "
        "`floss_license` and `floss_license_osi` are answered Unmet, so the badge reads *in progress*. Every other criterion is answered Met or N/A with the evidence below.",
        "",
        "## Owner steps",
        "",
        "1. Sign in at <https://www.bestpractices.dev/> with GitHub and add this repository; the form pre-fills from `.bestpractices.json`.",
        "2. Click *Save (and continue)* once per section to re-run the automation.",
        "3. Answer `know_secure_design` and `know_common_errors` yourself (suggested text below).",
        "4. Run `python scripts/set_best_practices_badge.py <project id>` to put the badge in the README.",
        "",
        "## Suggested owner statements",
        "",
    ]
    for key, text in OWNER_TEXT.items():
        lines += [f"- **{key}**: {text}"]
    lines += ["", "## Answers", "", "| Criterion | Status | Evidence |", "|---|---|---|"]
    for key, (status, why) in ANSWERS.items():
        lines.append(f"| `{key}` | {status} | {why.replace('|', '/')} |")
    return "\n".join(lines) + "\n"


def targets() -> dict[Path, str]:
    return {
        ROOT / ".bestpractices.json": json.dumps(build_json(), indent=2, ensure_ascii=False) + "\n",
        ROOT / "docs" / "operations" / "best-practices.md": build_doc(),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--write", action="store_true")
    group.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    stale = []
    for path, text in targets().items():
        current = path.read_bytes().decode("utf-8").replace("\r\n", "\n") if path.exists() else None
        if current != text:
            stale.append(path)
            if args.write:
                path.write_bytes(text.encode("utf-8"))
    if args.check and stale:
        print("stale: " + ", ".join(p.name for p in stale), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
