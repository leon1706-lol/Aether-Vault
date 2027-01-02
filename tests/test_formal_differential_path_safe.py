"""`relpath.rel_path_problem` (registry rules) against its Lean model."""
from __future__ import annotations

from av_areas.system.service.formal import load_cases
from av_core.relpath import rel_path_problem


def test_python_matches_the_lean_model():
    cases = load_cases("path_safe")["cases"]
    assert len(cases) >= 300
    for index, case in enumerate(cases):
        path = case["input"]["path"]
        assert (rel_path_problem(path, windows=False) is None) == case["expected"]["valid"], (index, path)


def test_the_cases_cover_both_outcomes():
    assert {c["expected"]["valid"] for c in load_cases("path_safe")["cases"]} == {True, False}
