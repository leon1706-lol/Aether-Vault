"""Golden results for the research heads on the committed inputs in examples/ (see examples/README.md)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

pytest.importorskip("numpy")

from python.av_cli.main import cli  # noqa: E402

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


def run_json(*args):
    result = CliRunner().invoke(cli, ["--output", "json", *args])
    return result, json.loads(result.output)


def ex(*parts):
    return str(EXAMPLES.joinpath(*parts))


# aero: the ISA 1976 standard-atmosphere table values at sea level and 11 km (geopotential)

@pytest.mark.parametrize("altitude,t,p,rho", [("0", 288.15, 101325.0, 1.2250), ("11000", 216.65, 22632.06, 0.36392)])
def test_isa_matches_the_published_table(altitude, t, p, rho):
    result, env = run_json("aero", "isa", altitude, "--geopotential")
    assert result.exit_code == 0
    data = env["data"]
    assert data["temperature_k"] == pytest.approx(t, abs=0.01)
    assert data["pressure_pa"] == pytest.approx(p, rel=1e-4)
    assert data["density_kg_m3"] == pytest.approx(rho, rel=1e-3)


def test_nondim_cruise_case():
    result, env = run_json("aero", "nondim", "--velocity", "250", "--length", "3", "--altitude", "10000")
    data = env["data"]
    assert result.exit_code == 0 and data["mach"] == pytest.approx(0.8346, abs=1e-3)
    assert data["reynolds"] == pytest.approx(2.1276e7, rel=1e-3)


# physics

def test_validate_the_surrogate_against_the_exact_solution():
    result, env = run_json("physics", "validate", "--pred", ex("physics", "pred.npz"), "--ref", ex("physics", "ref.npz"),
                           "--fields", "u", "--mask", "valid", "--norm", "all")
    field = env["data"]["fields"][0]
    assert result.exit_code == 0 and field["elements"] == 155
    assert field["rel_l2"] == pytest.approx(0.003626, rel=1e-3) and field["rmse"] == pytest.approx(0.001786, rel=1e-3)


def test_invariant_checks_pass_on_the_surrogate_and_fail_when_broken(tmp_path):
    spec = ex("physics", "spec.yaml")
    result, env = run_json("physics", "check", ex("physics", "pred.npz"), "--spec", spec)
    assert result.exit_code == 0 and env["data"]["failed"] == 0
    np = pytest.importorskip("numpy")
    broken = tmp_path / "broken.npz"
    np.savez(broken, u=np.full((5, 33), 7.0))
    result, env = run_json("physics", "check", str(broken), "--spec", spec)
    assert result.exit_code == 15 and env["error"]["code"] == "validation"


def test_ensemble_is_scored_against_the_truth():
    result, env = run_json("physics", "uq", "--samples", ex("physics", "ensemble.npz"), "--truth", ex("physics", "truth.npz"))
    field = env["data"]["fields"][0]
    assert result.exit_code == 0 and field["members"] == 16 and field["coverage"] == pytest.approx(1.0)
    assert field["crps"] == pytest.approx(0.000795, rel=1e-2)


# math

def test_sympy_decides_each_identity():
    result, env = run_json("math", "sympy", "--file", ex("math", "identities.jsonl"))
    data = env["data"]
    assert result.exit_code == 0 and (data["equivalent"], data["different"], data["unknown"]) == (2, 1, 0)
    assert data["results"][2]["counterexample"]["x"] is not None


def test_lean_inventory_counts_declarations_without_building():
    result, env = run_json("math", "lean", ex("math"), "--no-build")
    totals = env["data"]["totals"]
    assert result.exit_code == 0 and (totals["theorems"], totals["defs"], totals["sorry"]) == (2, 1, 0)


# quant

def test_metrics_of_the_seeded_returns():
    result, env = run_json("quant", "metrics", ex("quant", "returns.csv"), "--returns-col", "ret", "--freq", "daily")
    metrics = env["data"]["metrics"]
    assert result.exit_code == 0 and metrics["n"] == 504
    assert metrics["sharpe"] == pytest.approx(0.4415, abs=1e-3) and metrics["max_drawdown"] == pytest.approx(0.2313, abs=1e-3)


def test_leakage_audit_is_clean_then_catches_look_ahead(tmp_path):
    args = ["quant", "leakage", "--features", ex("quant", "features.csv"), "--labels", ex("quant", "labels.csv"),
            "--time-col", "t", "--feature-time-col", "observed"]
    result, env = run_json(*args)
    assert result.exit_code == 0 and env["data"]["look_ahead_violations"] == 0
    late = tmp_path / "late.csv"
    late.write_bytes(b"t,observed,momentum\n" + b"".join(f"{i},{i + 3},0.1\n".encode() for i in range(200)))
    args[args.index(ex("quant", "features.csv"))] = str(late)
    result, env = run_json(*args)
    assert result.exit_code == 15 and env["error"]["data"]["look_ahead_violations"] == 200


def test_purged_cv_manifest_is_deterministic():
    args = ["quant", "cv", "--times", ex("quant", "returns.csv"), "--time-col", "idx", "--n-splits", "4", "--purge", "5"]
    first, again = run_json(*args)[1], run_json(*args)[1]
    assert first["data"] == again["data"] and first["data"]["folds"][0]["train_ranges"] == [[126, 504]]
    assert first["data"]["folds"][1]["train_ranges"] == [[0, 121], [252, 504]]
