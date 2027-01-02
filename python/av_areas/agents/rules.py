"""The agents area's decisions: what a plan document should hold, and which gate rules a promotion must pass."""
from __future__ import annotations

PLAN_KEYS = ("hypotheses", "ablations", "budget", "stop_rules")


def plan_problems(document: object) -> list[str]:
    """What a plan document lacks. A plan is a message to others, so a missing key is a remark, not an error."""
    if not isinstance(document, dict):
        return ["plan document must be a JSON object"]
    problems = [f"missing recommended key: {key!r}" for key in PLAN_KEYS if key not in document]
    problems += [f"'{key}' must be a list" for key in ("hypotheses", "stop_rules")
                 if key in document and not isinstance(document[key], list)]
    return problems
