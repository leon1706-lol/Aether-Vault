"""`update_check._is_outdated` against its Lean model."""
from __future__ import annotations

from av_areas.system.service.formal import load_cases
from av_cli.update_check import _is_outdated


def test_python_matches_the_lean_model():
    cases = load_cases("update_check")["cases"]
    assert len(cases) >= 300
    for index, case in enumerate(cases):
        g = case["input"]
        assert _is_outdated(g["current"], g["latest"]) == case["expected"]["outdated"], (index, g)


def test_the_cases_cover_both_outcomes():
    assert {c["expected"]["outdated"] for c in load_cases("update_check")["cases"]} == {True, False}
