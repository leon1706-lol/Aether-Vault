"""`av_server.holds_rules` against the Lean model."""
from __future__ import annotations

from av_areas.system.service.formal import load_cases
from python.av_server.holds_rules import may_release, may_remove


def test_legal_hold():
    cases = load_cases("legal_hold")["cases"]
    assert len(cases) >= 300
    for case in cases:
        given, expected = case["input"], case["expected"]
        assert may_remove(set(given["held"]), given["project"]) == expected["remove"], given
        assert may_release(given["reason"], f"u{given['setter']}", f"u{given['releaser']}",
                           given["two_person"]) == expected["release"], given
