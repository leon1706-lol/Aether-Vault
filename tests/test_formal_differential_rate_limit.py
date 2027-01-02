"""`av_server.rate_limit` against its Lean model."""
from __future__ import annotations

from av_areas.system.service.formal import load_cases
import pytest

from av_server.rate_limit import Limit, WindowRateLimiter, parse_limit


def test_parse_matches_the_lean_model():
    cases = [c for c in load_cases("rate_limit")["cases"] if c["kind"] == "parse"]
    assert len(cases) >= 200
    for index, case in enumerate(cases):
        want = case["expected"]
        spec = case["input"]["spec"]
        if want["kind"] == "invalid":
            with pytest.raises(ValueError):
                parse_limit(spec)
        elif want["kind"] == "disabled":
            assert parse_limit(spec) is None, (index, spec)
        else:
            assert parse_limit(spec) == Limit(want["count"], want["window"]), (index, spec)


def test_window_counter_matches_the_lean_model():
    cases = [c for c in load_cases("rate_limit")["cases"] if c["kind"] == "window"]
    assert len(cases) >= 60
    for index, case in enumerate(cases):
        g = case["input"]
        clock = [0]
        limiter = WindowRateLimiter({"x": Limit(g["max_requests"], g["window"])}, now_fn=lambda: clock[0])  # noqa: B023
        got = []
        for t in g["times"]:
            clock[0] = t
            got.append(limiter.check("c", "x"))
        assert got == case["expected"]["retry"], (index, g)
