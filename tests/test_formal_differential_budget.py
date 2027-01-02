"""`budget_rules.exceeded_dims` against its Lean model."""
from __future__ import annotations

from av_areas.system.service.formal import load_cases, to_float
from av_server.budget_rules import exceeded_dims


def test_python_matches_the_lean_model():
    cases = load_cases("budget")["cases"]
    assert len(cases) >= 200
    for index, case in enumerate(cases):
        g = case["input"]
        got = exceeded_dims(to_float(g["compute_used"]), to_float(g["compute_limit"]), to_float(g["storage_used"]),
                            to_float(g["storage_limit"]), to_float(g["steps_used"]), to_float(g["step_limit"]))
        assert got == case["expected"]["dims"], (index, g)
