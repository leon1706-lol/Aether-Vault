"""`revparse` against its Lean model (formal/AetherVaultFormal/RevParse.lean)."""
from __future__ import annotations

from av_areas.system.service.formal import load_cases
from av_engine.revparse import is_hex_prefix, parse_rev, pick_prefix, walk


def test_python_matches_the_lean_model():
    kinds = set()
    for index, case in enumerate(load_cases("rev_parse")["cases"]):
        g, want, kind = case["input"], case["expected"], case["kind"]
        kinds.add(kind)
        if kind == "parse":
            try:
                base, ops = parse_rev(g["rev"])
                got = {"base": base, "ops": [[k, n] for k, n in ops]}
            except ValueError:
                got = None
            assert got == want["parsed"], (index, g)
        elif kind == "walk":
            parents = g["parents"]
            ops = [(k, n) for k, n in g["ops"]]
            result = walk(f"c{g['start']}", ops, lambda c: [f"c{p}" for p in parents[int(c[1:])]])  # noqa: B023
            assert result == (None if want["result"] is None else f"c{want['result']}"), (index, g)
        elif kind == "pick":
            match, hits = pick_prefix(g["prefix"], g["candidates"])
            assert match == want["match"] and sorted(hits) == sorted(want["hits"]), (index, g)
        elif kind == "hex":
            assert is_hex_prefix(g["text"]) == want["hex"], (index, g)
    assert kinds == {"parse", "walk", "pick", "hex"}


def test_the_cases_cover_both_outcomes():
    cases = load_cases("rev_parse")["cases"]
    assert any(c["kind"] == "parse" and c["expected"]["parsed"] is None for c in cases)
    assert any(c["kind"] == "parse" and c["expected"]["parsed"] is not None for c in cases)
    assert any(c["kind"] == "walk" and c["expected"]["result"] is None for c in cases)
