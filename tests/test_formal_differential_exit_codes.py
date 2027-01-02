"""`av_core.errors.exit_code` (the command line and the SDK use it) against its Lean model."""
from __future__ import annotations

from av_areas.system.service.formal import load_cases
from av_core.errors import EXIT_CODES, exit_code
from av_sdk.exceptions import error_from_code


def test_python_matches_the_lean_model():
    cases = load_cases("exit_codes")["cases"]
    assert len(cases) >= 13
    for case in cases:
        code = case["input"]["code"]
        assert exit_code(code) == case["expected"]["exit"], code
        assert error_from_code(code, "m").exit_code == case["expected"]["exit"], code


def test_every_python_code_is_in_the_model():
    modelled = {c["input"]["code"] for c in load_cases("exit_codes")["cases"]}
    assert set(EXIT_CODES) <= modelled
