"""The promotion-policy decision as pure functions over plain data."""
from __future__ import annotations
from typing import Any

from av_engine.policies import OPERATORS as OPS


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


def run_checks(checks: list[dict[str, Any]], metrics: dict[str, Any]) -> tuple[bool, list[dict[str, Any]]]:
    """(all passed, one row per check) for a canary suite against one commit's metrics."""
    results, all_passed = [], True
    for check in checks:
        metric, op, threshold = str(check.get("metric")), check.get("op", "<"), check.get("threshold")
        value = metrics.get(metric) if check.get("metric") is not None else None
        ok = value is not None and op in OPS and threshold is not None and OPS[op](value, threshold)
        all_passed = all_passed and ok
        results.append({"name": check.get("name", check.get("metric")), "metric": check.get("metric"), "op": op,
                        "threshold": threshold, "value": value, "passed": ok})
    return all_passed, results


def exceeded_dims(compute_used: float, compute_limit: float | None,
                  storage_used: int, storage_limit: int | None,
                  steps_used: int, step_limit: int | None) -> list[str]:
    """A dimension is exceeded when it has a limit and usage is strictly above it
    (usage exactly at the limit is still allowed)."""
    dims = []
    if compute_limit is not None and compute_used > compute_limit:
        dims.append("compute_seconds")
    if storage_limit is not None and storage_used > storage_limit:
        dims.append("storage_bytes")
    if step_limit is not None and steps_used > step_limit:
        dims.append("steps")
    return dims
