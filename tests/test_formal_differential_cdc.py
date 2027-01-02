"""C++ `CdcCutter` (via `aether_core.chunk_and_hash_file`) against its Lean model (formal/AetherVaultFormal/Cdc.lean)."""
from __future__ import annotations

import pytest

from av_areas.system.service.formal import load_cases

aether_core = pytest.importorskip("aether_core")

_M = (1 << 64) - 1


def _gear_head(n):
    state, out = 0x9E3779B97F4A7C15, []
    for _ in range(n):
        state = (state + 0x9E3779B97F4A7C15) & _M
        z = state
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & _M
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & _M
        out.append(z ^ (z >> 31))
    return out


def test_cut_sizes_match_the_lean_model(tmp_path):
    cases = [c for c in load_cases("cdc")["cases"] if c.get("kind") != "gear"]
    assert len(cases) >= 300
    multi = 0
    for index, case in enumerate(cases):
        g = case["input"]
        path = tmp_path / "f.bin"
        path.write_bytes(bytes(g["bytes"]))
        got = [c["size"] for c in aether_core.chunk_and_hash_file(str(path), g["min"], g["avg"], g["max"])]
        assert got == case["expected"]["sizes"], (index, g["min"], g["avg"], g["max"], len(g["bytes"]))
        assert sum(got) == len(g["bytes"])
        multi += len(got) > 1
    assert multi > 100


def test_gear_table_head_matches_the_splitmix_definition():
    case = next(c for c in load_cases("cdc")["cases"] if c.get("kind") == "gear")
    assert case["expected"]["head"] == _gear_head(case["input"]["n"])
