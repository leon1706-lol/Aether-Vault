"""Hash-locked CI requirements: present, current, fully hashed, and used by the workflows."""
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import compile_requirements as cr  # noqa: E402


def test_every_profile_has_a_current_lock_file():
    assert cr.main(["--check"]) == 0


def test_check_reports_stale_locks(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(cr, "OUT", tmp_path)
    assert cr.main(["--check"]) == 1
    assert "missing or stale" in capsys.readouterr().err


@pytest.mark.parametrize("profile", sorted(cr.PROFILES))
def test_every_pin_carries_hashes(profile):
    text = cr.lock_path(profile).read_text(encoding="utf-8")
    pins = re.findall(r"^[A-Za-z0-9_.\[\]-]+==\S+.*?\\\n(?:\s+--hash=sha256:[0-9a-f]{64}(?: \\)?\n)+", text, re.M)
    names = re.findall(r"^[A-Za-z0-9_.\[\]-]+==", text, re.M)
    assert names and len(pins) == len(names), f"{profile}: a pin without --hash"
    assert not re.search(r"^aether-vault", text, re.M) and "file://" not in text


def test_lite_locks_hold_no_main_dependency():
    for profile in ("lite", "lock-lite"):
        text = cr.lock_path(profile).read_text(encoding="utf-8")
        assert not re.search(r"^(fastapi|uvicorn|sqlalchemy|asyncpg|alembic|redis|httpx)==", text, re.M), profile
    assert re.search(r"^fastapi==", cr.lock_path("lock-main").read_text(encoding="utf-8"), re.M)


def test_requirements_txt_says_what_the_packages_ask_for():
    """A floor raised only in requirements.txt never reaches a user; Dependabot did that twice."""
    text = (ROOT / "requirements.txt").read_text(encoding="utf-8").replace("\r\n", "\n")
    assert text == cr.flat_requirements(), "run scripts/compile_requirements.py"


def test_extra_aliases_expand():
    assert "h5py>=3.10" in cr.requirement_lines("dev-sci") and "pytest>=7.4.0" in cr.requirement_lines("dev")
    assert cr.requirement_lines("docs") == list(cr.PROFILES["docs"][1])


def test_workflows_install_from_the_locks():
    # Unpinned installs allowed: the plugin job (torch comes from the CPU index) and installs of just-built artifacts.
    allowed = ("--index-url", "lightning", "./dist/", '"$WHEEL"', "$wheel", "$sdist")
    for wf in (ROOT / ".github" / "workflows").glob("*.yml"):
        for no, line in enumerate(wf.read_text(encoding="utf-8").splitlines(), 1):
            if "pip install" not in line or "--require-hashes" in line or "--no-deps" in line:
                continue
            assert any(a in line for a in allowed), f"{wf.name}:{no} installs without hashes: {line.strip()}"


def test_the_lock_commands_exist_in_ci():
    tests_yml = (ROOT / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
    assert "requirements/ci/build.txt" in tests_yml and "--no-deps --no-build-isolation -e ." in tests_yml
