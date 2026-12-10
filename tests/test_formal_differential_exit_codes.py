"""`core._EXIT_CODES` and the SDK error mapping against their Lean model."""
from __future__ import annotations

from av_cli.formal import load_cases
from av_cli.core import _EXIT_CODES, EXIT_VALIDATION
from av_sdk.exceptions import error_from_code


def test_python_matches_the_lean_model():
    cases = load_cases("exit_codes")["cases"]
    assert len(cases) >= 13
    for case in cases:
        code = case["input"]["code"]
        assert _EXIT_CODES.get(code, EXIT_VALIDATION) == case["expected"]["exit"], code
        assert error_from_code(code, "m").exit_code == case["expected"]["exit"], code


def test_every_python_code_is_in_the_model():
    modelled = {c["input"]["code"] for c in load_cases("exit_codes")["cases"]}
    assert set(_EXIT_CODES) <= modelled
