"""`av_server.plan_rules` against its Lean model."""
from __future__ import annotations

from datetime import datetime, timedelta

from av_areas.system.service.formal import load_cases
from av_server.plan_rules import Source, access_state, effective_plan

ORIGIN = datetime(2027, 1, 1)


def at(seconds):
    return None if seconds is None else ORIGIN + timedelta(seconds=seconds)


def test_python_matches_the_lean_model():
    cases = load_cases("plans")["cases"]
    assert len(cases) >= 500
    for index, case in enumerate(cases):
        g, want = case["input"], case["expected"]
        sources = [Source(s["kind"], s["plan"], at(s["ends_at"]), at(s["failed_at"])) for s in g["sources"]]
        now = at(g["now"])
        assert [access_state(s, now) for s in sources] == want["states"], (index, g)
        got = effective_plan(sources, now, "admin" if g["staff"] else None)
        assert got == {key: want[key] for key in ("plan", "source", "state")}, (index, g)
    assert {s for c in cases for s in c["expected"]["states"]} == {"active", "grace", "read_only", "expired"}
