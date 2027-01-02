"""`av_integrations.rules.organisation` against the Lean models."""
from __future__ import annotations

from av_areas.system.service.formal import load_cases
from python.av_integrations.rules.organisation import (
    approval_holds, lease, may_approve, region_allowed, suggest_role, turn_key, verify_meets, window_open, within)


def test_lease():
    cases = load_cases("migration_lease")["cases"]
    assert len(cases) >= 300
    for case in cases:
        given = case["input"]
        holder = None if given["holder"] is None else f"w{given['holder']}"
        assert lease(holder, given["expires"], f"w{given['worker']}", given["now"]) == case["expected"]["verdict"], given


def test_approval():
    for case in load_cases("migration_approval")["cases"]:
        given, expected = case["input"], case["expected"]
        assert may_approve(given["review"], f"u{given['requester']}", f"u{given['approver']}",
                           given["four_eyes"]) == expected["may"], given
        approved = None if given["approved"] is None else f"h{given['approved']}"
        assert approval_holds(approved, f"h{given['plan']}") == expected["holds"], given


def test_window():
    for case in load_cases("migration_window")["cases"]:
        given = case["input"]
        assert window_open(given["start"], given["end"], given["minute"]) == case["expected"]["open"], given


def test_permission_map():
    cases = load_cases("permission_map")["cases"]
    assert len(cases) >= 300
    for case in cases:
        given = case["input"]
        assert suggest_role(given["level"], set(given["grantable"])) == case["expected"]["role"], given


def test_turns():
    for case in load_cases("migration_fair")["cases"]:
        given = case["input"]
        first, second = (turn_key(*given[name], given["now"], given["limit"]) for name in ("a", "b"))
        assert (first < second) == case["expected"]["first"], given


def test_company_rule_checks():
    for case in load_cases("migration_rules")["cases"]:
        given, expected = case["input"], case["expected"]
        assert region_allowed(given["allowed"], given["region"]) == expected["region"], given
        assert verify_meets(given["required"], given["actual"]) == expected["verify"], given
        assert within(given["limit"], given["value"]) == expected["within"], given
