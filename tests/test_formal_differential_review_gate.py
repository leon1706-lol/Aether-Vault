"""`review_gate.review_decision` against its Lean model."""
from __future__ import annotations

from av_areas.system.service.formal import load_cases
from av_core.review_gate import review_decision


def test_python_matches_the_lean_model():
    cases = load_cases("review_gate")["cases"]
    assert len(cases) >= 100
    for index, case in enumerate(cases):
        given = case["input"]
        decisions = ["approve" if ok else "reject" for ok in given["approvals"]]
        allowed, reason = review_decision(decisions, given["open_critiques"])
        assert allowed == case["expected"]["allowed"], (index, given)
        assert (reason is None) == allowed
