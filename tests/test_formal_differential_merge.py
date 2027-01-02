"""`merge` three-way tree merge against its Lean model (formal/AetherVaultFormal/Merge.lean)."""
from __future__ import annotations

from av_areas.system.service.formal import load_cases
from av_engine.merge import summarize_changes, three_way_tree_merge, tree_is_flat


def _tree(obj):
    return {path: {"v": value} for path, value in obj.items()}


def test_python_matches_the_lean_model():
    cases = load_cases("merge")["cases"]
    merges = [c for c in cases if c["kind"] == "merge"]
    assert len(merges) >= 300
    for index, case in enumerate(merges):
        g, want = case["input"], case["expected"]
        merged, conflicts = three_way_tree_merge(_tree(g["base"]), _tree(g["ours"]), _tree(g["theirs"]))
        assert merged == _tree(want["merged"]), (index, g)
        assert conflicts == want["conflicts"], (index, g)
        assert summarize_changes(_tree(g["base"]), _tree(g["ours"])) == (want["added"], want["removed"], want["changed"]), (index, g)
    assert any(c["expected"]["conflicts"] for c in merges) and any(not c["expected"]["conflicts"] for c in merges)


def test_flat_trees():
    for case in (c for c in load_cases("merge")["cases"] if c["kind"] == "flat"):
        assert tree_is_flat({k: {} for k in case["input"]["keys"]}) == case["expected"]["flat"], case
