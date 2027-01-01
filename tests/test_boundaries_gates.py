"""V1.9.0: boundary tests for the pure gates (policy, freeze, review, budget): at the limit and
one step either side, so an off-by-one or flipped comparison cannot survive."""
import pytest

from python.av_core.freeze_gate import frozen_blocks
from python.av_areas.evaluation.rules import evaluate
from python.av_core.review_gate import review_decision
from python.av_server.budget_rules import exceeded_dims


@pytest.mark.parametrize("op,cand,thr,ok", [
    ("<", 0.5, 0.5, False), ("<", 0.4999, 0.5, True), ("<=", 0.5, 0.5, True), ("<=", 0.5001, 0.5, False),
    (">", 0.5, 0.5, False), (">", 0.5001, 0.5, True), (">=", 0.5, 0.5, True), (">=", 0.4999, 0.5, False),
])
def test_threshold_boundaries(op, cand, thr, ok):
    assert evaluate({"metric": "m", "op": op, "threshold": thr}, {"m": cand}, None)[0] is ok


def test_baseline_comparison_uses_the_operator():
    pol = {"metric": "m", "op": "<", "baseline_ref": "main~1"}
    assert evaluate(pol, {"m": 1}, {"m": 2})[0] is True
    assert evaluate(pol, {"m": 2}, {"m": 2})[0] is False
    assert evaluate(pol, {"m": 1}, {})[0] is False and evaluate(pol, {"m": 1}, None)[0] is False


@pytest.mark.parametrize("policy,cand", [
    ({}, {"m": 1}), ({"metric": "m", "op": "!="}, {"m": 1}), ({"metric": "m", "threshold": 1}, {}),
    ({"metric": "m", "threshold": 1}, {"m": True}), ({"metric": "m", "threshold": 1}, {"m": "1"}),
    ({"metric": "m"}, {"m": 1}),
])
def test_missing_or_bad_inputs_deny(policy, cand):
    assert evaluate(policy, cand, None)[0] is False


def test_default_operator_is_less_than():
    assert evaluate({"metric": "m", "threshold": 1}, {"m": 0}, None)[0] is True
    assert evaluate({"metric": "m", "threshold": 1}, {"m": 1}, None)[0] is False


@pytest.mark.parametrize("frozen,action,blocked", [
    (True, "promote", True), (True, "self_edit", True), (True, "rollback", False), (True, "read", False),
    (False, "promote", False), (False, "self_edit", False),
])
def test_freeze_blocks_only_promotion_and_self_edit(frozen, action, blocked):
    assert frozen_blocks(frozen, action) is blocked


def test_review_needs_an_approval_and_no_open_critique():
    assert review_decision(["approve"], 0) == (True, None)
    assert review_decision(["approve", "reject"], 0)[0] is True
    assert review_decision(["reject"], 0)[0] is False and review_decision([], 0)[0] is False
    allowed, why = review_decision(["approve"], 1)
    assert allowed is False and "1 open critique" in why


@pytest.mark.parametrize("used,limit,exceeded", [(9, 10, False), (10, 10, False), (11, 10, True), (5, None, False)])
def test_budget_is_exceeded_only_strictly_above_the_limit(used, limit, exceeded):
    assert (exceeded_dims(used, limit, 0, None, 0, None) == ["compute_seconds"]) is exceeded
    assert (exceeded_dims(0, None, used, limit, 0, None) == ["storage_bytes"]) is exceeded
    assert (exceeded_dims(0, None, 0, None, used, limit) == ["steps"]) is exceeded


def test_budget_reports_every_dimension_in_a_fixed_order():
    assert exceeded_dims(2, 1, 2, 1, 2, 1) == ["compute_seconds", "storage_bytes", "steps"]
