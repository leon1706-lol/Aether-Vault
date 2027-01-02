"""`freeze_gate.frozen_blocks` against its Lean model."""
from __future__ import annotations

from av_areas.system.service.formal import load_cases
from av_core.freeze_gate import frozen_blocks


def test_python_matches_the_lean_model():
    cases = load_cases("freeze_gate")["cases"]
    assert len(cases) == 12
    for case in cases:
        given = case["input"]
        assert frozen_blocks(given["frozen"], given["action"]) == case["expected"]["blocked"], given
