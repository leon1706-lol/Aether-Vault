"""The promotion-policy decision as pure functions over plain data."""
from __future__ import annotations
from typing import Any

OPS = {
    "<": lambda a, b: a < b,
    "<=": lambda a, b: a <= b,
    ">": lambda a, b: a > b,
    ">=": lambda a, b: a >= b,
}


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def evaluate(policy: dict[str, Any], candidate_metrics: dict[str, Any] | None, baseline_metrics: dict[str, Any] | None) -> tuple[bool, str]:
    """(allowed, reason) for one metric rule against the candidate's (and baseline's) metrics."""
    metric = policy.get("metric")
    op = policy.get("op", "<")
    base_ref = policy.get("baseline_ref")
    if not metric:
        return False, "policy has no metric"
    if op not in OPS:
        return False, f"unknown operator: {op}"
    cand = (candidate_metrics or {}).get(metric)
    if cand is None:
        return False, f"candidate has no metric '{metric}'"
    if not _is_number(cand):
        return False, f"candidate metric '{metric}' is not a number: {cand!r}"
    if base_ref:
        base = (baseline_metrics or {}).get(metric)
        if base is None:
            return False, f"baseline ref '{base_ref}' has no metric '{metric}'"
        if not _is_number(base):
            return False, f"baseline ref '{base_ref}' metric '{metric}' is not a number: {base!r}"
        ok = OPS[op](cand, base)
        return ok, f"{metric}: {cand} {op} {base} (baseline {base_ref}) → {'PASS' if ok else 'DENY'}"
    threshold = policy.get("threshold")
    if threshold is None:
        return False, "policy needs baseline_ref or threshold"
    ok = OPS[op](cand, float(threshold))
    return ok, f"{metric}: {cand} {op} {threshold} → {'PASS' if ok else 'DENY'}"
