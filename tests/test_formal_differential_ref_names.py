"""`refnames.ref_name_problem` against its Lean model."""
from __future__ import annotations

from av_areas.system.service.formal import load_cases
from av_core.refnames import ref_name_problem


def test_python_matches_the_lean_model():
    cases = load_cases("ref_names")["cases"]
    assert len(cases) >= 300
    for index, case in enumerate(cases):
        name = case["input"]["name"]
        assert (ref_name_problem(name) is None) == case["expected"]["valid"], (index, name)


def test_the_cases_cover_both_outcomes():
    assert {c["expected"]["valid"] for c in load_cases("ref_names")["cases"]} == {True, False}
