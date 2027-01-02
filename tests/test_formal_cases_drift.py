"""Every committed case file was generated from the current Lean specs (`av prove --regen-cases` after a spec edit)."""
from __future__ import annotations

from av_areas.system.service.formal import REPO_ROOT, load_cases, spec_sha256, targets

FORMAL_ROOT = REPO_ROOT / "formal"


def test_every_case_file_has_cases():
    assert targets(), "no case files"
    for target in targets():
        assert load_cases(target)["cases"], target


def test_case_files_match_the_current_specs():
    for target in targets():
        data = load_cases(target)
        assert data["spec_sha256"] == spec_sha256(FORMAL_ROOT, data["spec_files"]), (
            f"{target}: formal/ changed since its cases were generated - run `av prove --regen-cases`")
