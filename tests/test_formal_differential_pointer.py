"""`pointer.parse_pointer` against its Lean model (formal/AetherVaultFormal/Pointer.lean)."""
from __future__ import annotations

from av_areas.system.service.formal import load_cases
from pathlib import Path

from av_engine.pointer import create_pointer, parse_pointer


def test_python_matches_the_lean_model():
    cases = load_cases("pointer")["cases"]
    assert len(cases) >= 400
    for index, case in enumerate(cases):
        got = parse_pointer(case["input"]["content"])
        want = case["expected"]["parsed"]
        if want is None:
            assert got is None, (index, case["input"])
        else:
            assert got is not None, (index, case["input"])
            assert (got["version"], got["hash"], got["size"], got.get("original_path")) == (
                want["version"], want["hash"], want["size"], want["path"]), (index, case["input"])
    outcomes = {c["expected"]["parsed"] is None for c in cases}
    assert outcomes == {True, False}


def test_a_written_pointer_parses_back():
    digest = "ab" * 32
    parsed = parse_pointer(create_pointer(Path("dir/model.pt"), digest, 42))
    assert parsed == {"version": "v1", "hash": digest, "size": 42, "original_path": "model.pt"}
