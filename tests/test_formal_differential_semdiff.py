"""`semdiff.diff_trees` against its Lean model (formal/AetherVaultFormal/Semdiff.lean)."""
from __future__ import annotations

from av_areas.system.service.formal import load_cases
from av_engine.semdiff import diff_trees


def _tree(obj):
    return {
        path: {"hash": str(e["hash"]), "size": e["size"], "type": "file",
               "layers": [{"name": str(l["name"]), "hash": str(l["hash"]), "size": l["size"]} for l in e["layers"]],
               "chunks": [{"hash": str(c["hash"]), "size": c["size"]} for c in e["chunks"]]}
        for path, e in obj.items()
    }


def test_python_matches_the_lean_model():
    cases = load_cases("semdiff")["cases"]
    assert len(cases) >= 250
    for index, case in enumerate(cases):
        g, want = case["input"], case["expected"]
        old, new = _tree(g["old"]), _tree(g["new"])
        got = diff_trees(old, new)
        assert [f["path"] for f in got["files"]["added"]] == want["added"], (index, g)
        assert [f["path"] for f in got["files"]["removed"]] == want["removed"], (index, g)
        assert [f["path"] for f in got["files"]["changed"]] == want["changed"], (index, g)
        assert (got["totals"]["bytes_before"], got["totals"]["bytes_after"]) == (want["bytes_before"], want["bytes_after"]), (index, g)
        assert [(m["path"], m["layers_changed"], m["layers_total"], m["bytes_changed"], m["bytes_total"]) for m in got["models"]] == [
            (m["path"], m["layers_changed"], m["layers_total"], m["bytes_changed"], m["bytes_total"]) for m in want["models"]], (index, g)
        assert (got["chunks"]["new"], got["chunks"]["reused"]) == (want["chunks_new"], want["chunks_reused"]), (index, g)


def test_a_tree_diffed_with_itself_is_empty_and_swapping_sides_swaps_added_and_removed():
    for case in load_cases("semdiff")["cases"][:60]:
        old, new = _tree(case["input"]["old"]), _tree(case["input"]["new"])
        assert diff_trees(old, old)["files"] == {"added": [], "removed": [], "changed": []}
        forward, backward = diff_trees(old, new)["files"], diff_trees(new, old)["files"]
        assert [f["path"] for f in forward["added"]] == [f["path"] for f in backward["removed"]]
        assert [f["path"] for f in forward["changed"]] == [f["path"] for f in backward["changed"]]
