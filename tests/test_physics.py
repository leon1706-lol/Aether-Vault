"""`av physics`: surrogate validation, invariant checks, uncertainty scoring (V1.8.0)."""
import json
import math
import sys
import textwrap

import pytest
from click.testing import CliRunner

np = pytest.importorskip("numpy")

from python.av_cli.main import cli  # noqa: E402


def run(*args):
    return CliRunner().invoke(cli, list(args))


def run_json(*args):
    result = CliRunner().invoke(cli, ["--output", "json", *args])
    return result, json.loads(result.output)


def save(path, **arrays):
    np.savez(path, **arrays)
    return str(path)


# --- validate ------------------------------------------------------------------------------

def test_validate_norms_match_hand_computation(tmp_path):
    ref = save(tmp_path / "ref.npz", p=np.ones(100), t=np.full(100, 300.0))
    pred = save(tmp_path / "pred.npz", p=np.ones(100) + 0.1, t=np.full(100, 300.0))
    result, env = run_json("physics", "validate", "--pred", pred, "--ref", ref, "--norm", "all")
    assert result.exit_code == 0
    rows = {r["field"]: r for r in env["data"]["fields"]}
    assert rows["p"]["l2"] == pytest.approx(1.0) and rows["p"]["linf"] == pytest.approx(0.1)
    assert rows["p"]["rel_l2"] == pytest.approx(0.1) and rows["p"]["rmse"] == pytest.approx(0.1)
    assert rows["t"]["rel_l2"] == 0.0 and rows["t"]["allclose"] is True and rows["p"]["allclose"] is False
    assert env["data"]["metrics"]["physics.p.rel_l2"] == pytest.approx(0.1)
    assert env["data"]["metrics"]["physics.t.allclose"] == 1
    assert "p" in run("physics", "validate", "--pred", pred, "--ref", ref).output


def test_validate_fields_mask_and_errors(tmp_path):
    ref = save(tmp_path / "ref.npz", p=np.arange(10.0), q=np.zeros(10), keep=np.arange(10) < 5)
    pred = save(tmp_path / "pred.npz", p=np.arange(10.0) + np.where(np.arange(10) < 5, 0.0, 100.0), q=np.zeros(10))
    _, env = run_json("physics", "validate", "--pred", pred, "--ref", ref, "--fields", "p", "--mask", "keep", "--norm", "linf")
    assert [r["field"] for r in env["data"]["fields"]] == ["p"] and env["data"]["fields"][0]["linf"] == 0.0
    _, unmasked = run_json("physics", "validate", "--pred", pred, "--ref", ref, "--fields", "p", "--norm", "linf")
    assert unmasked["data"]["fields"][0]["linf"] == 100.0
    for extra, text in ((["--fields", "nope"], "not in both"), (["--mask", "nomask"], "mask array")):
        result, env = run_json("physics", "validate", "--pred", pred, "--ref", ref, *extra)
        assert result.exit_code == 15 and text in env["error"]["message"]
    other = save(tmp_path / "other.npz", z=np.zeros(3))
    result, env = run_json("physics", "validate", "--pred", pred, "--ref", other)
    assert result.exit_code == 15 and "share no array names" in env["error"]["message"]
    wrong = save(tmp_path / "wrong.npz", p=np.zeros(4))
    result, env = run_json("physics", "validate", "--pred", wrong, "--ref", ref, "--fields", "p")
    assert result.exit_code == 15 and "shape mismatch" in env["error"]["message"]
    result, env = run_json("physics", "validate", "--pred", pred, "--ref", ref, "--fields", "p", "--strict")
    assert result.exit_code == 15 and "outside tolerance" in env["error"]["message"]


def test_recorded_validation_gates_promotion_through_policy(repo):
    ref = save(repo / "ref.npz", p=np.ones(1000))
    save(repo / "pred.npz", p=np.ones(1000) * 1.001)
    (repo / "model.txt").write_text("v1", encoding="utf-8")
    assert run("add", "model.txt").exit_code == 0
    assert run("commit", "-m", "baseline", "--no-upload").exit_code == 0
    result, env = run_json("physics", "validate", "--pred", "pred.npz", "--ref", ref, "--record")
    assert result.exit_code == 0 and env["data"]["committed"]
    assert env["data"]["metrics"]["physics.p.rel_l2"] == pytest.approx(0.001)
    result, env = run_json("policy", "set", "main", "physics.p.rel_l2", "<", "--threshold", "0.05")
    assert result.exit_code == 0, result.output
    assert run("promote", "--into", "main").exit_code == 0       # 0.001 < 0.05
    save(repo / "pred.npz", p=np.ones(1000) * 1.2)               # the surrogate drifts
    result, env = run_json("physics", "validate", "--pred", "pred.npz", "--ref", ref, "--record")
    assert env["data"]["metrics"]["physics.p.rel_l2"] == pytest.approx(0.2)
    denied = run("promote", "--into", "main")
    assert denied.exit_code == 16, denied.output                 # DENY: 0.2 !< 0.05


def test_record_needs_a_report_path_inside_the_repo(repo, tmp_path_factory):
    ref = save(repo / "ref.npz", p=np.ones(4))
    result, env = run_json("physics", "validate", "--pred", ref, "--ref", ref, "--record", "--report",
                           str(tmp_path_factory.mktemp("outside") / "r.json"))
    assert result.exit_code == 15 and "inside the repository" in env["error"]["message"]


# --- check -----------------------------------------------------------------------------------

def write_spec(path, checks):
    path.write_text(json.dumps({"checks": checks}), encoding="utf-8")
    return str(path)


def test_each_invariant_rule(tmp_path):
    data = save(tmp_path / "r.npz", p=np.array([1.0, 2.0, 3.0]), neg=np.array([1.0, -1.0]), bad=np.array([1.0, np.nan]),
                x=np.array([0.0, 1.0, 1.0, 2.0]), down=np.array([3.0, 2.0, 1.0]),
                mass_in=np.array([[1.0, 2.0], [3.0, 4.0]]), mass_out=np.array([[2.0, 1.0], [4.0, 3.0]]))
    cases = [
        ({"type": "finite", "field": "p"}, True), ({"type": "finite", "field": "bad"}, False),
        ({"type": "positive", "field": "p"}, True), ({"type": "positive", "field": "neg"}, False),
        ({"type": "bounds", "field": "p", "min": 1, "max": 3}, True), ({"type": "bounds", "field": "p", "max": 2.5}, False),
        ({"type": "monotone", "field": "x"}, True), ({"type": "monotone", "field": "x", "strict": True}, False),
        ({"type": "monotone", "field": "down", "direction": "decreasing"}, True),
        ({"type": "sum", "field": "mass_in", "vs": "mass_out"}, True),
        ({"type": "sum", "field": "mass_in", "vs": "mass_out", "axis": 0}, False),   # per-column sums differ
        ({"type": "sum", "field": "p", "equals": 6.0}, True), ({"type": "sum", "field": "p", "equals": 7.0}, False),
        ({"type": "positive", "field": "missing"}, False), ({"type": "wat", "field": "p"}, False),
        ({"type": "sum", "field": "p"}, False), ({"type": "positive"}, False),
    ]
    for rule, expected in cases:
        result, env = run_json("physics", "check", data, "--spec", write_spec(tmp_path / "s.json", [rule]))
        assert (result.exit_code == 0) is expected, (rule, result.output)
        report = env["data"] if expected else env["error"]["data"]
        assert report["ok"] is expected and report["checks"][0]["ok"] is expected
    result, env = run_json("physics", "check", data, "--spec", write_spec(tmp_path / "s.json", cases[0:1] and [{"type": "finite", "field": "p"}, {"type": "positive", "field": "neg", "name": "no-negatives"}]))
    assert result.exit_code == 15 and "no-negatives" in env["error"]["message"]
    assert env["error"]["data"]["passed"] == 1 and env["error"]["data"]["failed"] == 1


def test_residual_function_is_the_pinn_hook(repo):
    (repo / "pde_hook_a.py").write_text(textwrap.dedent('''
        import numpy as np
        def laplace(arrays):
            u = arrays["u"]
            return u[2:] - 2 * u[1:-1] + u[:-2]          # second difference of a linear profile is 0
        def boom(arrays):
            raise ZeroDivisionError("bad pde")
        def nan(arrays):
            return np.array([np.nan])
    '''), encoding="utf-8")
    data = save(repo / "u.npz", u=np.linspace(0, 1, 50))
    spec = write_spec(repo / "s.json", [{"type": "residual", "function": "pde_hook_a:laplace", "tol": 1e-9, "name": "laplace"}])
    result, env = run_json("physics", "check", data, "--spec", spec)
    row = env["data"]["checks"][0]
    assert result.exit_code == 0 and row["l2"] < 1e-12 and row["linf"] < 1e-12
    bent = save(repo / "u.npz", u=np.linspace(0, 1, 50) ** 2)           # curvature 2*h^2 per step
    result, env = run_json("physics", "check", bent, "--spec", spec)
    row = env["error"]["data"]["checks"][0]
    assert result.exit_code == 15 and row["linf"] == pytest.approx(2 / 49 ** 2) and not row["ok"]
    spec_linf = write_spec(repo / "s2.json", [{"type": "residual", "function": "pde_hook_a:laplace", "tol": 1.0, "norm": "linf"}])
    assert run("physics", "check", bent, "--spec", spec_linf).exit_code == 0
    for func, text in (("pde_hook_a:boom", "ZeroDivisionError"), ("pde_hook_a:nan", "non-finite"),
                       ("pde_hook_a:missing", "cannot load"), ("nomodule_xyz:f", "cannot load"), ("noseparator", "module:callable")):
        _, env = run_json("physics", "check", data, "--spec", write_spec(repo / "s3.json", [{"type": "residual", "function": func}]))
        assert text in json.dumps(env["error"]["data"]["checks"][0])


def test_check_record_commits_measured_values(repo):
    data = save(repo / "r.npz", p=np.array([1.0, 2.0, 3.0]), a=np.array([5.0]), b=np.array([5.0]))
    spec = write_spec(repo / "s.json", [{"type": "positive", "field": "p"}, {"type": "sum", "field": "a", "vs": "b", "name": "mass"}])
    result, env = run_json("physics", "check", data, "--spec", spec, "--record")
    assert result.exit_code == 0 and env["data"]["committed"]
    assert env["data"]["metrics"]["physics.checks.passed"] == 2 and env["data"]["metrics"]["physics.check.mass"] == 0.0
    bad = write_spec(repo / "s.json", [{"type": "bounds", "field": "p", "max": 2}])
    result, env = run_json("physics", "check", data, "--spec", bad, "--record")
    assert result.exit_code == 15                                            # a failing run is still recorded
    from python.av_cli.history import collect_all_commits

    newest = collect_all_commits(repo, 1)[0]
    assert newest["metrics"]["physics.checks.failed"] == 1 and "physics:check" in newest["tags"]


def test_check_rejects_bad_specs(tmp_path):
    data = save(tmp_path / "r.npz", p=np.ones(2))
    for body in ("{nope", json.dumps({"checks": []}), json.dumps([1])):
        (tmp_path / "bad.json").write_text(body, encoding="utf-8")
        result, _ = run_json("physics", "check", data, "--spec", str(tmp_path / "bad.json"))
        assert result.exit_code == 15


def test_yaml_spec_when_pyyaml_is_available(tmp_path):
    pytest.importorskip("yaml")
    data = save(tmp_path / "r.npz", p=np.ones(2))
    (tmp_path / "s.yaml").write_text("checks:\n  - {type: positive, field: p}\n", encoding="utf-8")
    assert run("physics", "check", data, "--spec", str(tmp_path / "s.yaml")).exit_code == 0


# --- uq -------------------------------------------------------------------------------------

def test_uq_calibrated_ensemble_covers_at_the_nominal_level(tmp_path):
    rng = np.random.default_rng(0)
    samples = save(tmp_path / "s.npz", u=rng.normal(size=(400, 3000)))
    truth = save(tmp_path / "t.npz", u=rng.normal(size=3000))
    result, env = run_json("physics", "uq", "--samples", samples, "--truth", truth, "--level", "0.9")
    row = env["data"]["fields"][0]
    assert result.exit_code == 0 and row["members"] == 400
    assert row["coverage"] == pytest.approx(0.9, abs=0.03)
    assert row["mean_width"] == pytest.approx(2 * 1.645, abs=0.15)
    assert row["crps"] == pytest.approx(1 / math.sqrt(math.pi), abs=0.03)       # CRPS of N(0,1) vs N(0,1)
    curve = {p["nominal"]: p["observed"] for p in row["calibration"]}
    assert set(curve) >= {0.1, 0.5, 0.9} and curve[0.5] == pytest.approx(0.5, abs=0.04)


def test_uq_flags_an_overconfident_ensemble_and_records(repo):
    rng = np.random.default_rng(1)
    samples = save(repo / "s.npz", u=0.3 * rng.normal(size=(200, 2000)))
    truth = save(repo / "t.npz", u=rng.normal(size=2000))
    result, env = run_json("physics", "uq", "--samples", samples, "--truth", truth, "--record")
    row = env["data"]["fields"][0]
    assert row["coverage"] < 0.4 and row["coverage_error"] > 0.5
    assert env["data"]["committed"] and "physics.u.coverage_error" in env["data"]["metrics"]


def test_uq_input_errors(tmp_path):
    good = save(tmp_path / "t.npz", u=np.zeros(5))
    cases = [(save(tmp_path / "one.npz", u=np.zeros((1, 5))), good, "at least 2"),
             (save(tmp_path / "shape.npz", u=np.zeros((3, 4))), good, "samples"),
             (save(tmp_path / "other.npz", v=np.zeros((3, 5))), good, "share no array names")]
    for samples, truth, text in cases:
        result, env = run_json("physics", "uq", "--samples", samples, "--truth", truth)
        assert result.exit_code == 15 and text in env["error"]["message"], env
    result, _ = run_json("physics", "uq", "--samples", cases[0][0], "--truth", good, "--level", "1.5")
    assert result.exit_code == 15
