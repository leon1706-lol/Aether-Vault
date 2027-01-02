"""`merge.find_merge_base` against its Lean model, and against a brute-force ancestor oracle."""
from __future__ import annotations

from av_areas.system.service.formal import load_cases
from av_engine.merge import find_merge_base


def _ancestors(parents, node):
    seen, stack = set(), [node]
    while stack:
        n = stack.pop()
        if n not in seen:
            seen.add(n)
            stack.extend(parents[n])
    return seen


def test_python_matches_the_lean_model_and_the_oracle():
    cases = load_cases("merge_base")["cases"]
    assert len(cases) >= 200
    found = none = 0
    for index, case in enumerate(cases):
        g = case["input"]
        parents = g["parents"]
        commits = {f"c{i}": {"parents": [f"c{p}" for p in ps]} for i, ps in enumerate(parents)}
        got = find_merge_base(commits.get, f"c{g['ours']}", f"c{g['theirs']}")
        want = case["expected"]["base"]
        assert got == (None if want is None else f"c{want}"), (index, g)
        common = _ancestors(parents, g["ours"]) & _ancestors(parents, g["theirs"])
        assert (got is None) == (not common), (index, g)
        if got is not None:
            assert int(got[1:]) in common
            found += 1
        else:
            none += 1
    assert found and none
