"""Properties proved in QuantStats/Physics/Aero/LeanInventory/MachineRemap.lean, checked on the real Python."""
from __future__ import annotations

import math

import pytest
from hypothesis import given, settings, strategies as st

np = pytest.importorskip("numpy")

from av_areas.research.service import aero
from av_areas.research.service import maths
from av_areas.research.service import physics
from av_areas.research.service import quant
from av_engine.machine import hardware_class, remap_text

_P = settings(max_examples=120, deadline=None)


def _longest(values):
    peak, run, best = values[0], 0, 0
    for v in values[1:]:
        peak = max(peak, v)
        run = run + 1 if v < peak else 0
        best = max(best, run)
    return best


@_P
@given(st.lists(st.integers(-20, 20), min_size=1, max_size=30))
def test_longest_below_peak_matches_the_model_and_is_bounded(values):
    got = quant._longest_below_peak(np.array(values, dtype="float64"))
    assert got == _longest(values) and got <= len(values)
    assert quant._longest_below_peak(np.array(sorted(values), dtype="float64")) == 0


@_P
@given(st.lists(st.booleans(), max_size=12))
def test_physics_pass_fail_counts(oks):
    rows = [{"name": f"c{i}", "ok": ok} for i, ok in enumerate(oks)]
    metrics = physics.metrics_from_checks({"passed": sum(oks), "failed": len(oks) - sum(oks), "checks": rows})
    assert metrics["physics.checks.passed"] + metrics["physics.checks.failed"] == len(oks)
    assert (metrics["physics.checks.failed"] == 0) == all(oks)


@_P
@given(st.floats(0.1, 50), st.floats(0.1, 50), st.floats(0.5, 3), st.floats(1e-6, 1e-3), st.floats(0.1, 20))
def test_nondim_scale_invariance(v, length, rho, mu, k):
    a = aero.nondim(velocity=v, length=length, rho=rho, mu=mu, temperature=288.0)
    b = aero.nondim(velocity=v * k, length=length / k, rho=rho, mu=mu, temperature=288.0)
    assert math.isclose(a["reynolds"], b["reynolds"], rel_tol=1e-9)
    assert math.isclose(b["mach"], a["mach"] * k, rel_tol=1e-9) and a["dynamic_pressure_pa"] >= 0


def _inv(keys):
    return {"files": [{"file": "f", "declarations": [{"name": k, "kind": "theorem", "statement": "s", "sorry": False}
                                                    for k in keys]}], "totals": {"sorry": 0, "theorems": len(keys), "theorems_with_sorry": 0}}


@_P
@given(st.lists(st.text("abc", min_size=1, max_size=2), unique=True, max_size=6),
       st.lists(st.text("abc", min_size=1, max_size=2), unique=True, max_size=6))
def test_inventory_diff_self_empty_and_reverse_swaps(a, b):
    same = maths.diff_inventories(_inv(a), _inv(a))
    assert same["added"] == same["removed"] == [] and same["changed"] == []
    fwd, back = maths.diff_inventories(_inv(a), _inv(b)), maths.diff_inventories(_inv(b), _inv(a))
    assert fwd["added"] == back["removed"] and fwd["removed"] == back["added"]


@_P
@given(st.integers(0, 40), st.integers(0, 40))
def test_lean_score_is_a_fraction(total, bad):
    bad = min(bad, total)
    inv = {"totals": {"theorems": total, "theorems_with_sorry": bad}}
    score = maths.lean_score(inv, {"status": "ok"})
    assert 0.0 <= score <= 1.0 and (total == 0 or bad or score == 1.0)
    assert maths.lean_score(inv, {"status": "failed"}) == 0.0


@_P
@given(st.one_of(st.none(), st.floats(0, 128)), st.booleans(), st.floats(0, 128))
def test_hardware_class_thresholds_are_monotone(ram, gpu, extra):
    hw = {"ram_gb": ram, "gpu": {"x": 1} if gpu else None, "torch": {"cuda_available": gpu}}
    cls = hardware_class(hw)
    assert (cls == "lowmem") == (ram is not None and ram < 6)
    if cls == "workstation":
        assert hardware_class({**hw, "ram_gb": ram + extra}) == "workstation"
    assert hardware_class({"ram_gb": None}) == "default"


def test_remap_with_no_replacements_is_the_identity():
    assert remap_text("C:/old/proj and /old/proj-other", {}) == "C:/old/proj and /old/proj-other"
    assert remap_text("/old/proj/x /old/proj-other", {"/old/proj": "/new/proj"}) == "/new/proj/x /old/proj-other"
