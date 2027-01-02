"""`gc_mark._mark_from_root` against its Lean model and a brute-force reachability oracle."""
from __future__ import annotations

from av_areas.system.service.formal import load_cases
from types import SimpleNamespace

from av_server.gc_mark import _mark_from_root


def _rows(trees):
    return {
        f"t{i}": [
            SimpleNamespace(
                child_tree_hash=None if r["child"] is None else f"t{r['child']}",
                object_hash=None if r["object"] is None else f"h{r['object']}",
                # the first checksum list sits on the entry, the rest on layers of their own
                blocks=f"h{r['blocks'][0]}" if r["blocks"] else None,
                layers=[{"hash": f"h{x}"} for x in r["layers"]] + [{"hash": f"h{x}", "blocks": f"h{x}"} for x in r["blocks"][1:]],
                chunks=[{"hash": f"h{x}"} for x in r["chunks"]],
            ) for r in rows
        ] for i, rows in enumerate(trees)
    }


def _oracle(trees, root):
    seen, order = set(), [root]
    while order:
        t = order.pop()
        if t in seen or t >= len(trees):
            continue
        seen.add(t)
        order.extend(r["child"] for r in trees[t] if r["child"] is not None)
    alive = set()
    for t in seen:
        for r in trees[t]:
            if r["object"] is not None:
                alive.add(r["object"])
            alive.update(r["layers"])
            alive.update(r["chunks"])
            alive.update(r["blocks"])
    return alive


def test_python_matches_the_lean_model_and_the_oracle():
    cases = load_cases("gc_mark")["cases"]
    assert len(cases) >= 200
    nonempty = 0
    for index, case in enumerate(cases):
        g = case["input"]
        alive, visited = set(), set()
        _mark_from_root(f"t{g['root']}", _rows(g["trees"]), visited, alive)
        want = {f"h{x}" for x in case["expected"]["alive"]}
        assert alive == want, (index, g)
        assert want == {f"h{x}" for x in _oracle(g["trees"], g["root"])}, (index, g)
        nonempty += bool(want)
    assert nonempty > 50
