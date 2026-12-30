"""Company rules: a minimum every project must meet. They are checked in addition to a project's own policy, so a
project can be stricter but never looser."""
from __future__ import annotations

import operator
import re

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from sqlalchemy import select

from . import authz, migration_policy, plan_state
from .database import get_session
from .models import DBAuditLog, DBCommit, DBOrgRules, DEFAULT_TENANT_ID, utcnow_naive

router = APIRouter()
FLAGS = ("require_review", "require_canaries", "require_signature")
OPERATORS = {"<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge}
_BRANCH = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")


def _audit(db, who: str, action: str, tenant_id: str, details: dict | None = None, status_code: int = 200) -> None:
    db.add(DBAuditLog(username=who, action=action, details=details, status_code=status_code, tenant_id=tenant_id,
                      ts=utcnow_naive()))


def validate(rules) -> dict:
    if not isinstance(rules, dict) or set(rules) - {*FLAGS, "promotion", "branches", "driver", "migration"}:
        raise ValueError(f"rules may hold {', '.join(FLAGS)}, promotion, branches, driver and migration")
    out = {flag: bool(rules[flag]) for flag in FLAGS if flag in rules}
    branches = rules.get("branches", ["main"])
    if not isinstance(branches, list) or not branches or not all(isinstance(b, str) and _BRANCH.match(b)
                                                                for b in branches):
        raise ValueError("branches is a list of branch names")
    out["branches"] = branches
    checks = rules.get("promotion", [])
    if not isinstance(checks, list):
        raise ValueError("promotion is a list of metric rules")
    for check in checks:
        baseline = check.get("baseline") if isinstance(check, dict) else None
        if not isinstance(check, dict) or not isinstance(check.get("metric"), str) or not check["metric"] \
                or check.get("operator") not in OPERATORS \
                or not (baseline == "previous" or (isinstance(baseline, (int, float)) and not isinstance(baseline, bool))):
            raise ValueError("a metric rule has a metric, an operator (< <= > >=) and a baseline: a number or 'previous'")
    out["promotion"] = [{k: c[k] for k in ("metric", "operator", "baseline")} for c in checks]
    if "driver" in rules:
        out["driver"] = validate_driver(rules["driver"])
    if "migration" in rules:
        out["migration"] = migration_policy.validate(rules["migration"])
    return out


DRIVER_MODES = ("read-only", "overlay", "commit", "writeback")


def validate_driver(block) -> dict:
    """What AV Driver clients must keep to: allowed modes, signed commits only, cache and bandwidth caps, mount audit."""
    wrong = ValueError("driver may hold modes (a list), signed_only, audit_mounts, protected_writeback, cache_gb and "
                       "bandwidth_mbps (numbers over 0)")
    flags = ("signed_only", "audit_mounts", "protected_writeback")
    if not isinstance(block, dict) or set(block) - {"modes", "cache_gb", "bandwidth_mbps", *flags}:
        raise wrong
    out: dict = {flag: bool(block[flag]) for flag in flags if flag in block}
    if "modes" in block:
        modes = block["modes"]
        if not isinstance(modes, list) or not modes or not all(m in DRIVER_MODES for m in modes):
            raise wrong
        out["modes"] = modes
    for cap in ("cache_gb", "bandwidth_mbps"):
        if cap in block:
            value = block[cap]
            if not isinstance(value, (int, float)) or isinstance(value, bool) or value <= 0:
                raise wrong
            out[cap] = value
    return out


async def of(db, tenant_id: str | None) -> dict | None:
    row = await db.get(DBOrgRules, tenant_id or DEFAULT_TENANT_ID)
    return row.rules if row else None


def stricter_improver_policy(policy: dict | None, rules: dict | None, branch: str) -> dict | None:
    """The project's policy plus every requirement the company adds for this branch."""
    if not rules or branch not in rules["branches"]:
        return policy
    required = {flag: True for flag in FLAGS if rules.get(flag)}
    return {**(policy or {}), **required} if required else policy


async def refused_ref_update(db, tenant_id: str, branch: str, new_hash: str, current_hash: str | None) -> str | None:
    """Why the company's metric rules refuse moving `branch` to `new_hash`, or None."""
    rules = await of(db, tenant_id)
    if not rules or branch not in rules["branches"] or not rules["promotion"] or new_hash == current_hash:
        return None

    async def metrics_of(commit_hash: str | None) -> dict:
        if not commit_hash:
            return {}
        return (await db.execute(select(DBCommit.metrics).where(DBCommit.hash == commit_hash))).scalar_one_or_none() \
            or {}

    new, old = await metrics_of(new_hash), await metrics_of(current_hash)
    for check in rules["promotion"]:
        name, sign, baseline = check["metric"], check["operator"], check["baseline"]
        limit = old.get(name) if baseline == "previous" else baseline
        if limit is None:
            continue  # nothing to compare with yet
        value = new.get(name)
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            return f"{branch} needs the metric {name}"
        if not OPERATORS[sign](value, limit):
            return f"{name} is {value}, the company rule needs {sign} {limit}"
    return None


def _caller(request: Request):
    principal = getattr(request.state, "principal", None)
    tenant_id = principal.tenant_id if principal and principal.tenant_id else DEFAULT_TENANT_ID
    who = principal.username if principal and principal.username else "anonymous"
    return principal, tenant_id, who


async def _manage(db, request: Request) -> tuple[str, str]:
    principal, tenant_id, who = _caller(request)
    if not authz.has_scope(getattr(request.state, "scopes", None), "admin"):
        raise HTTPException(status_code=403, detail="scope_denied: admin is required")
    await plan_state.require_feature(db, tenant_id, "org_rules", principal.platform_role if principal else None)
    return tenant_id, who


@router.get("/api/org-rules")
async def show(request: Request, db=Depends(get_session)):
    _, tenant_id, _ = _caller(request)
    return {"rules": await of(db, tenant_id)}


@router.post("/api/org-rules/test")
async def test_rules(request: Request, body: dict = Body(...), db=Depends(get_session)):
    """What the given rules would say to one migration plan. Nothing is saved."""
    await _manage(db, request)
    try:
        rules = validate(body.get("rules"))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    plan = body.get("plan")
    if not isinstance(plan, dict):
        raise HTTPException(status_code=422, detail="plan must be an object")
    return {"refusals": migration_policy.refusals(rules.get("migration"), str(body.get("source", "")),
                                                  str(body.get("target", "")), plan)}


@router.put("/api/org-rules")
async def set_rules(request: Request, body: dict = Body(...), db=Depends(get_session)):
    tenant_id, who = await _manage(db, request)
    try:
        rules = validate(body.get("rules"))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    row = await db.get(DBOrgRules, tenant_id)
    if row is None:
        db.add(DBOrgRules(tenant_id=tenant_id, rules=rules, updated_by=who))
    else:
        row.rules, row.updated_by, row.updated_at = rules, who, utcnow_naive()
    _audit(db, who, "org_rules.set", tenant_id, {"rules": rules})
    await db.commit()
    return {"rules": rules}


@router.delete("/api/org-rules")
async def clear_rules(request: Request, db=Depends(get_session)):
    tenant_id, who = await _manage(db, request)
    row = await db.get(DBOrgRules, tenant_id)
    if row is not None:
        await db.delete(row)
    _audit(db, who, "org_rules.clear", tenant_id)
    await db.commit()
    return {"rules": None}
