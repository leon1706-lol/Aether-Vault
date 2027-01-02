"""`stage_math` against its Lean model."""
from __future__ import annotations

from av_areas.system.service.formal import load_cases
from av_engine import stage_math


def test_python_matches_the_lean_model():
    cases = load_cases("stage_workers")["cases"]
    assert len(cases) >= 200
    for index, case in enumerate(cases):
        g, want = case["input"], case["expected"]
        pool = stage_math.pool_size(g["threads"], g["cpus"], g["pool_max"])
        budget = stage_math.worker_budget_mb(g["buffer_cap_bytes"])
        assert pool == want["pool"] and budget == want["budget_mb"], (index, g)
        assert stage_math.stage_workers(g["threads"], pool, g["available_mb"], g["reserve_mb"], budget, g["hard_max"]) == want["workers"], (index, g)
        assert stage_math.native_cap(g["native_requested"], g["native_ceiling"]) == want["native"], (index, g)
