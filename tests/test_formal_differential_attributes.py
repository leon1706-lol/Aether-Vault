"""`attributes.load_attributes` / `flags_for` against their Lean model."""
from __future__ import annotations

from av_areas.system.service.formal import load_cases
from av_engine.attributes import flags_for, load_attributes


def test_python_matches_the_lean_model(tmp_path):
    cases = load_cases("attributes")["cases"]
    assert len(cases) >= 250
    for index, case in enumerate(cases):
        g, want = case["input"], case["expected"]
        (tmp_path / ".avattributes").write_text("\n".join(g["lines"]) + "\n", encoding="utf-8")
        rules = load_attributes(tmp_path)
        assert len(rules) == want["rules"], (index, g)
        assert flags_for(rules, g["path"]) == set(want["flags"]), (index, g)
    assert any(c["expected"]["flags"] for c in cases) and any(not c["expected"]["flags"] for c in cases)
