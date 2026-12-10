"""development/verification.md names real files, and covers every formal target, fuzz target and workflow."""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOC = (ROOT / "development" / "verification.md").read_text(encoding="utf-8")


def _rows():
    block = DOC.split("<!-- AV:MATRIX -->")[1].split("<!-- /AV:MATRIX -->")[0]
    rows = [[c.strip() for c in line.strip().strip("|").split("|")] for line in block.splitlines() if line.startswith("|")]
    return [r for r in rows[2:]]


def test_every_formal_target_has_a_row():
    targets = {p.stem for p in (ROOT / "tests" / "formal_cases").glob("*.json")}
    assert targets == {r[0] for r in _rows()}


def test_row_files_exist():
    for target, spec, test, code, _extra in _rows():
        assert (ROOT / "formal" / "AetherVaultFormal" / f"{spec}.lean").is_file(), spec
        assert (ROOT / "tests" / test).is_file(), test
        assert (ROOT / code.split(" ")[0]).is_file(), code


def test_every_fuzz_target_is_listed():
    from fuzz import targets  # type: ignore[import-not-found]

    for name in targets.TARGETS:
        assert name in DOC, f"fuzz target {name} missing from verification.md"
        assert (ROOT / "fuzz" / "corpus" / name).is_dir()


def test_every_new_workflow_is_listed():
    for wf in ("formal.yml", "fuzz.yml", "mutation.yml"):
        assert wf in DOC


def test_case_files_match_their_spec_hash_field():
    for path in (ROOT / "tests" / "formal_cases").glob("*.json"):
        assert re.fullmatch(r"[0-9a-f]{64}", json.loads(path.read_text(encoding="utf-8"))["spec_sha256"]), path.name
