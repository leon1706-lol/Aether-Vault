"""OpenSSF Best Practices: answers cover every passing criterion, files are current, badge script works."""
import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import best_practices  # noqa: E402
import set_best_practices_badge as badge  # noqa: E402

# Passing-level criteria of the upstream criteria.yml (coreinfrastructure/best-practices-badge).
CRITERIA = """description_good interact contribution contribution_requirements floss_license floss_license_osi
license_location documentation_basics documentation_interface sites_https discussion english maintained repo_public
repo_track repo_interim repo_distributed version_unique version_semver version_tags release_notes release_notes_vulns
report_process report_tracker report_responses enhancement_responses report_archive vulnerability_report_process
vulnerability_report_private vulnerability_report_response build build_common_tools build_floss_tools test
test_invocation test_most test_continuous_integration test_policy tests_are_added tests_documented_added warnings
warnings_fixed warnings_strict know_secure_design know_common_errors crypto_published crypto_call crypto_floss
crypto_keylength crypto_working crypto_weaknesses crypto_pfs crypto_password_storage crypto_random delivery_mitm
delivery_unsigned vulnerabilities_fixed_60_days vulnerabilities_critical_fixed no_leaked_credentials static_analysis
static_analysis_common_vulnerabilities static_analysis_fixed static_analysis_often dynamic_analysis
dynamic_analysis_unsafe dynamic_analysis_enable_assertions dynamic_analysis_fixed""".split()


def test_every_passing_criterion_has_an_answer():
    assert list(best_practices.ANSWERS) == CRITERIA


def test_generated_files_are_current():
    assert best_practices.main(["--check"]) == 0


def test_check_reports_stale_files(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(best_practices, "targets", lambda: {tmp_path / "missing.json": "x"})
    assert best_practices.main(["--check"]) == 1
    assert "stale" in capsys.readouterr().err


def test_write_creates_missing_files(tmp_path, monkeypatch):
    target = tmp_path / "out.json"
    monkeypatch.setattr(best_practices, "targets", lambda: {target: "{}\n"})
    assert best_practices.main(["--write"]) == 0
    assert target.read_text(encoding="utf-8") == "{}\n"


def test_floss_license_stays_unmet_under_polyform():
    assert best_practices.ANSWERS["floss_license"][0] == "Unmet"
    assert "PolyForm" in (ROOT / "LICENSE").read_text(encoding="utf-8")


def test_only_owner_statements_are_left_open():
    assert {k for k, (status, _) in best_practices.ANSWERS.items() if status == "?"} == set(best_practices.OWNER_TEXT)


def test_json_shape_matches_what_the_site_reads():
    data = json.loads((ROOT / ".bestpractices.json").read_text(encoding="utf-8"))
    for key in CRITERIA:
        assert data[f"{key}_status"] in {"Met", "Unmet", "N/A", "?"}
        assert data[f"{key}_justification"]
    assert data["repo_url"] == best_practices.REPO


def test_justification_links_point_into_this_repository_or_site():
    for _status, why in best_practices.ANSWERS.values():
        for url in re.findall(r"https://\S+", why):
            assert url.startswith((best_practices.REPO, best_practices.SITE)), url


def test_linked_repo_files_exist():
    for _status, why in best_practices.ANSWERS.values():
        for rel in re.findall(re.escape(best_practices.BLOB) + r"/([^\s#)]+)", why):
            assert (ROOT / rel.rstrip(".,")).exists(), rel


def test_security_policy_states_what_the_criteria_claim():
    security = (ROOT / "SECURITY.md").read_text(encoding="utf-8")
    contributing = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
    assert "72 hours" in security and "60 days" in security and "leon1706-lol/Aether-Vault" in security
    assert "MUST come with automated tests" in contributing and "leon1706/aether-vault" not in security + contributing


def test_badge_replaces_the_placeholder():
    text = "x\n  <!-- AV:BESTPRACTICES <ID> -->\ny\n"
    out = badge.apply(text, 4242)
    assert "cii/level/4242" in out and "bestpractices.dev/projects/4242" in out and "AV:BESTPRACTICES" not in out


def test_badge_replaces_an_earlier_badge():
    once = badge.apply("<!-- AV:BESTPRACTICES <ID> -->", 1)
    assert "cii/level/2" in badge.apply(once, 2) and "cii/level/1" not in badge.apply(once, 2)


def test_badge_requires_a_place_to_go():
    with pytest.raises(ValueError):
        badge.apply("nothing here", 1)


def test_badge_cli_validates_the_id(capsys):
    assert badge.main([]) == 2
    assert badge.main(["abc"]) == 2
    assert badge.main(["0"]) == 2


def test_badge_cli_writes_the_readme(tmp_path, monkeypatch):
    readme = tmp_path / "README.md"
    readme.write_bytes(b"<!-- AV:BESTPRACTICES <ID> -->\n")
    monkeypatch.setattr(badge, "README", readme)
    assert badge.main(["77"]) == 0
    assert "cii/level/77" in readme.read_text(encoding="utf-8")
    readme.write_bytes(b"no badge")
    assert badge.main(["77"]) == 1
