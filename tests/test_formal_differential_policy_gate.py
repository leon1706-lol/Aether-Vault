"""`policy_gate.evaluate` against its Lean model (formal/AetherVaultFormal/PolicyGate.lean)."""
from __future__ import annotations

from av_areas.system.service.formal import load_cases, to_float
from av_areas.evaluation.rules import evaluate


def test_python_matches_the_lean_model():
    cases = load_cases("policy_gate")["cases"]
    assert len(cases) >= 200
    for index, case in enumerate(cases):
        given = case["input"]
        policy = {"metric": "m", "op": given["op"]}
        baseline = None
        if given["baseline"] is not None:
            policy["baseline_ref"] = "main~1"
            value = to_float(given["baseline"]["value"])
            baseline = {} if value is None else {"m": value}
        if given["threshold"] is not None:
            policy["threshold"] = to_float(given["threshold"])
        cand = to_float(given["candidate"])
        allowed, _ = evaluate(policy, {} if cand is None else {"m": cand}, baseline)
        assert allowed == case["expected"]["allowed"], (index, given)


def test_the_cases_cover_both_outcomes_and_every_operator():
    cases = load_cases("policy_gate")["cases"]
    assert {c["expected"]["allowed"] for c in cases} == {True, False}
    assert {c["input"]["op"] for c in cases} == {"<", "<=", ">", ">="}
    assert any(c["input"]["baseline"] is not None for c in cases) and any(c["input"]["candidate"] is None for c in cases)
