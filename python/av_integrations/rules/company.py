"""Company rules for migrations: the `migration` block of the company rules, checked against a job's plan.

What a rule needs to know and the plan does not say is refused."""
from __future__ import annotations

from fnmatch import fnmatchcase
from typing import Any

from av_integrations.rules import organisation as migration_rules

LISTS = ("sources", "targets", "regions", "conversions", "data_classes", "secrets", "sensitive", "approvers")
NUMBERS = ("max_bytes", "max_jobs", "retention_days")
FLAGS = ("require_approval", "unencrypted_paths")
SECRET_ACTIONS = ("exclude", "redact", "import")


def validate(block: object) -> dict[str, Any]:
    wrong = ValueError(f"migration may hold {', '.join(LISTS)} (lists of text), {', '.join(NUMBERS)} (whole numbers "
                       f"over 0), {', '.join(FLAGS)} (true or false) and verify (sample or full)")
    if not isinstance(block, dict) or set(block) - {*LISTS, *NUMBERS, *FLAGS, "verify"}:
        raise wrong
    for key, value in block.items():
        if key in LISTS and not (isinstance(value, list) and all(isinstance(v, str) and v for v in value)):
            raise wrong
        if key in NUMBERS and not (type(value) is int and value > 0):
            raise wrong
        if key in FLAGS and not isinstance(value, bool):
            raise wrong
    if block.get("verify", "full") not in migration_rules.VERIFY_LEVELS[1:]:
        raise wrong
    if set(block.get("secrets", ())) - set(SECRET_ACTIONS):
        raise ValueError(f"secrets lists the allowed actions: {', '.join(SECRET_ACTIONS)}")
    return dict(block)


def _number(value: object) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _texts(value: object) -> list[str]:
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def refusals(rules: dict[str, Any] | None, source: str, target: str, plan: dict[str, Any], connection_region: str | None = None,
             registry_region: str | None = None) -> list[str]:
    """Why the rules refuse this job; empty when they allow it."""
    if not rules:
        return []
    found = []
    for key, value, what in (("sources", source, "source"), ("targets", target, "target project")):
        if key in rules and not any(fnmatchcase(value, pattern) for pattern in rules[key]):
            found.append(f"the {what} '{value}' is not allowed")
    if "regions" in rules:
        given = plan.get("regions")
        regions: dict[str, Any] = given if isinstance(given, dict) else {}
        for side, region in (("source", connection_region or regions.get("source")),
                             ("target", registry_region or regions.get("target"))):
            if not migration_rules.region_allowed(rules["regions"], region if isinstance(region, str) else None):
                found.append(f"the {side} region {region or 'is unknown and'} is not allowed")
    if not migration_rules.within(rules.get("max_bytes"), _number(plan.get("bytes"))):
        found.append(f"the size must be known and at most {rules['max_bytes']} bytes")
    if not migration_rules.within(rules.get("retention_days"), _number(plan.get("retention_days"))):
        found.append(f"temporary data must be kept at most {rules['retention_days']} days")
    required = migration_rules.VERIFY_LEVELS.index(rules["verify"]) if "verify" in rules else None
    actual = plan.get("verify")
    levels = migration_rules.VERIFY_LEVELS
    if not migration_rules.verify_meets(required, levels.index(actual) if actual in levels else None):
        found.append(f"verification must be at least '{rules['verify']}'")
    for key, what in (("conversions", "conversion"), ("data_classes", "data class")):
        if key in rules:
            if not isinstance(plan.get(key), list):
                found.append(f"the plan does not list its {key.replace('_', ' ')}")
            found += [f"the {what} '{v}' is not allowed" for v in _texts(plan.get(key)) if v not in rules[key]]
    action = plan.get("on_secret", "stop")
    if "secrets" in rules and action != "stop" and action not in rules["secrets"]:
        found.append(f"found secrets may not be handled with '{action}'")
    if rules.get("unencrypted_paths") is False and plan.get("encrypted") is not True:
        found.append("every path the data takes must be encrypted")
    return found
