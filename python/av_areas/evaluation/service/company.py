"""Rules every project of a company must meet, as the registry keeps them."""
from __future__ import annotations

import json
from pathlib import Path

from av_core.errors import AVError
from av_engine import remote
from av_engine.callsite import repository

from .. import contracts


def _call(context, what: str, method: str, path: str, **request):
    return remote.administer(remote.registry(repository(context)), method, path, what=what, **request)


def _rules_file(path: str) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise AVError("validation", f"cannot read {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise AVError("validation", f"{path} must hold a JSON object")
    return data


def _promotion_check(text: str) -> dict:
    try:
        metric, sign, baseline = text.split()
        return {"metric": metric, "operator": sign, "baseline": baseline if baseline == "previous" else float(baseline)}
    except ValueError as exc:
        raise AVError("validation", f"--rule '{text}' is not METRIC OP VALUE.") from exc


def show(request: contracts.Nothing, context) -> dict:
    return _call(context, "policy company show", "GET", "/api/org-rules")


def set_rules(request: contracts.SetCompanyRules, context) -> dict:
    rules: dict = {"promotion": [_promotion_check(text) for text in request.checks]}
    for name, on in (("require_review", request.require_review), ("require_canaries", request.require_canaries),
                     ("require_signature", request.require_signature)):
        if on:
            rules[name] = True
    if request.branches:
        rules["branches"] = list(request.branches)
    block = {k: v for k, v in (("modes", list(request.driver_modes)), ("signed_only", request.driver_signed_only),
                               ("audit_mounts", request.driver_audit), ("cache_gb", request.driver_cache_gb),
                               ("bandwidth_mbps", request.driver_bandwidth_mbps)) if v}
    if block:
        rules["driver"] = block
    if request.migration_file:
        rules["migration"] = _rules_file(request.migration_file)
    return _call(context, "policy company set", "PUT", "/api/org-rules", json={"rules": rules})


def test_rules(request: contracts.TestCompanyRules, context) -> dict:
    body = {"rules": {"migration": _rules_file(request.rules_file)}, "plan": _rules_file(request.plan_file),
            "source": request.source, "target": request.target}
    return _call(context, "policy company test", "POST", "/api/org-rules/test", json=body)


def clear(request: contracts.Nothing, context) -> dict:
    return _call(context, "policy company clear", "DELETE", "/api/org-rules")
