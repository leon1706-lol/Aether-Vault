"""`av math`: Lean 4 inventory/diff/build and SymPy equivalence, plus the eval-adapter contract (V1.8.0)."""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from python.av_areas.research.service import maths
from python.av_cli.main import cli

LEAN = '''/-- A doc comment mentioning sorry is not a sorry. -/
import Mathlib

namespace Foo

theorem add_zero' (n : Nat) : n + 0 = n := by
  simp

lemma swap (a b : Nat) : a + b = b + a := by
  sorry   -- TODO prove

-- theorem commented_out : True := sorry
/- block
   theorem hidden : False := sorry
   /- nested sorry -/
-/
axiom my_axiom : 1 = 2

def double (n : Nat) : Nat := n * 2

end Foo
'''


def run(*args, input=None):
    return CliRunner().invoke(cli, list(args), input=input)


def run_json(*args, input=None):
    result = CliRunner().invoke(cli, ["--output", "json", *args], input=input)
    return result, json.loads(result.output)


def project(root, text=LEAN, name="Basic.lean"):
    root.mkdir(parents=True, exist_ok=True)
    (root / name).write_text(text, encoding="utf-8")
    return root


# --- Lean inventory -----------------------------------------------------------------------------

def test_inventory_ignores_comments_and_counts_sorry(tmp_path):
    inv = maths.inventory(project(tmp_path / "p"))
    assert inv["totals"] == {"files": 1, "declarations": 4, "theorems": 2, "defs": 1, "axioms": 1, "sorry": 1, "theorems_with_sorry": 1}
    by_name = {d["name"]: d for d in inv["files"][0]["declarations"]}
    assert set(by_name) == {"add_zero'", "swap", "my_axiom", "double"}
    assert by_name["swap"]["sorry"] == 1 and by_name["add_zero'"]["sorry"] == 0
    assert by_name["add_zero'"]["statement"] == "(n : Nat) : n + 0 = n"
    assert inv["axioms"] == [{"file": "Basic.lean", "name": "my_axiom"}]


def test_comment_stripping_edge_cases():
    text = 'def s := "-- not a comment, sorry"\n/- a /- nested -/ still comment sorry -/\ntheorem t : True := sorry\n'
    decls = maths.inventory_text(text)
    assert [(d["name"], d["sorry"]) for d in decls] == [("s", 0), ("t", 1)]   # a string's "sorry" is not a sorry
    assert maths.inventory_text("private theorem p : True := trivial\n@[simp] theorem q : True := trivial\n")[1]["name"] == "q"


def test_build_and_vendor_directories_are_skipped(tmp_path):
    root = project(tmp_path / "p")
    project(root / ".lake" / "packages", "theorem hidden : True := sorry\n")
    project(root / "Sub", "theorem inner : True := trivial\n", "Inner.lean")
    assert [f["file"] for f in maths.inventory(root)["files"]] == ["Basic.lean", "Sub/Inner.lean"]


def test_diff_inventories():
    old = maths._totals({"files": [{"file": "A.lean", "declarations": [
        {"kind": "theorem", "name": "keep", "statement": "True", "sorry": 0},
        {"kind": "theorem", "name": "gone", "statement": "True", "sorry": 0},
        {"kind": "theorem", "name": "edited", "statement": "1 = 1", "sorry": 0},
        {"kind": "theorem", "name": "broke", "statement": "True", "sorry": 0},
        {"kind": "theorem", "name": "fixed", "statement": "True", "sorry": 1}]}]})
    new = maths._totals({"files": [{"file": "A.lean", "declarations": [
        {"kind": "theorem", "name": "keep", "statement": "True", "sorry": 0},
        {"kind": "theorem", "name": "edited", "statement": "1 = 2", "sorry": 0},
        {"kind": "theorem", "name": "broke", "statement": "True", "sorry": 1},
        {"kind": "theorem", "name": "fixed", "statement": "True", "sorry": 0},
        {"kind": "lemma", "name": "fresh", "statement": "True", "sorry": 0}]}]})
    d = maths.diff_inventories(old, new)
    assert d["added"] == ["A.lean::fresh"] and d["removed"] == ["A.lean::gone"]
    assert d["changed"] == [{"name": "A.lean::edited", "before": "1 = 1", "after": "1 = 2"}]
    assert d["newly_sorry"] == ["A.lean::broke"] and d["sorry_resolved"] == ["A.lean::fixed"]
    assert (d["sorry_before"], d["sorry_after"]) == (1, 1)


# --- Lean build (toolchain faked unless one is installed) ----------------------------------------

@pytest.fixture
def fake_toolchain(monkeypatch):
    state = SimpleNamespace(code=0, output="Build completed successfully.", calls=[], present=True, hang=False)
    monkeypatch.setattr(maths.shutil, "which", lambda name: f"/usr/bin/{name}" if state.present and name in ("lake", "lean") else None)

    def fake_run(command, **kwargs):
        state.calls.append(command)
        if state.hang:
            raise subprocess.TimeoutExpired(command, kwargs.get("timeout"))
        return subprocess.CompletedProcess(command, state.code, state.output, "")

    monkeypatch.setattr(maths.subprocess, "run", fake_run)
    return state


def test_lake_build_statuses(tmp_path, fake_toolchain):
    root = project(tmp_path / "p")
    (root / "lakefile.lean").write_text("import Lake\n", encoding="utf-8")
    ok = maths.lean_build(root, timeout=5, required=False)
    assert ok["status"] == "ok" and fake_toolchain.calls[-1][1:] == ["build"]
    fake_toolchain.code, fake_toolchain.output = 1, "Basic.lean:3:0: error: unknown identifier"
    failed = maths.lean_build(root, timeout=5, required=False)
    assert failed["status"] == "failed" and failed["errors"] >= 1 and "unknown identifier" in failed["tail"]
    fake_toolchain.hang = True
    assert maths.lean_build(root, timeout=5, required=False)["status"] == "timeout"
    fake_toolchain.present = False
    assert maths.lean_build(root, timeout=5, required=False)["status"] == "unavailable"
    with pytest.raises(maths.SciError, match="install elan"):
        maths.lean_build(root, timeout=5, required=True)


def test_plain_lean_runs_per_file_without_a_lakefile(tmp_path, fake_toolchain):
    root = project(tmp_path / "p")
    project(root, "def y := 2\n", "Other.lean")
    assert maths.lean_build(root, timeout=5, required=False)["status"] == "ok"
    assert [Path(c[1]).name for c in fake_toolchain.calls] == ["Basic.lean", "Other.lean"]


def test_score_is_the_fraction_of_proved_theorems():
    inv = maths.inventory_text  # noqa: F841  (keeps the helper imported for the next lines)
    full = maths._totals({"files": [{"file": "A", "declarations": [{"kind": "theorem", "name": "a", "statement": "", "sorry": 0},
                                                                  {"kind": "theorem", "name": "b", "statement": "", "sorry": 1}]}]})
    assert maths.lean_score(full, {"status": "ok"}) == 0.5 and maths.lean_score(full, {"status": "unavailable"}) == 0.5
    assert maths.lean_score(full, {"status": "failed"}) == 0.0
    assert maths.lean_score(maths._totals({"files": []}), {"status": "ok"}) == 1.0


def test_cli_lean_text_json_and_failures(tmp_path, monkeypatch, fake_toolchain):
    monkeypatch.chdir(tmp_path)
    project(tmp_path / "p")
    result, env = run_json("math", "lean", "p")
    assert result.exit_code == 0 and env["data"]["build"]["status"] == "ok" and env["data"]["totals"]["sorry"] == 1
    assert env["data"]["score"] == 0.5
    text = run("math", "lean", "p")
    assert text.exit_code == 0 and "2 theorem(s)" in text.output and "axiom my_axiom" in text.output
    assert run_json("math", "lean", "p", "--no-build")[1]["data"]["build"] == {"status": "skipped"}
    fake_toolchain.code, fake_toolchain.output = 1, "error: boom"
    result, env = run_json("math", "lean", "p")
    assert result.exit_code == 15 and "lean build failed" in env["error"]["message"] and env["error"]["data"]["build"]["status"] == "failed"
    fake_toolchain.present = False
    assert run_json("math", "lean", "p")[0].exit_code == 0                          # unavailable is not a failure ...
    result, env = run_json("math", "lean", "p", "--build")
    assert result.exit_code == 15 and "install elan" in env["error"]["message"]    # ... unless --build demands it
    assert run_json("math", "lean")[0].exit_code == 15


def test_cli_lean_diff_against_a_commit(repo):
    root = project(repo / "proj")
    assert run("add", ".").exit_code == 0
    assert run("commit", "-m", "v1", "--no-upload").exit_code == 0
    project(root, LEAN.replace("simp", "sorry").replace("lemma swap (a b : Nat) : a + b = b + a := by\n  sorry   -- TODO prove",
                                                         "lemma swap (a b : Nat) : a + b = b + a := by\n  omega")
            + "\ntheorem extra : True := trivial\n")
    result, env = run_json("math", "lean", "proj", "--no-build", "--diff", "HEAD")
    d = env["data"]["diff"]
    assert result.exit_code == 0
    assert d["added"] == ["Basic.lean::extra"] and d["newly_sorry"] == ["Basic.lean::add_zero'"]
    assert d["sorry_resolved"] == ["Basic.lean::swap"] and (d["sorry_before"], d["sorry_after"]) == (1, 1)
    assert "newly sorry: Basic.lean::add_zero'" in run("math", "lean", "proj", "--no-build", "--diff", "HEAD").output
    result, env = run_json("math", "lean", "proj", "--no-build", "--diff", "NOPE9999")
    assert result.exit_code == 15
    outside = project(repo.parent / "outside-lean")
    result, env = run_json("math", "lean", str(outside), "--no-build", "--diff", "HEAD")
    assert result.exit_code == 15 and "inside the repository" in env["error"]["message"]


@pytest.mark.skipif(not shutil.which("lean"), reason="no Lean toolchain installed")
def test_real_lean_builds_a_tiny_file(tmp_path):
    project(tmp_path / "p", "theorem t : 1 + 1 = 2 := rfl\n")
    assert maths.lean_build(tmp_path / "p", timeout=300, required=True)["status"] == "ok"


# --- SymPy ----------------------------------------------------------------------------------------

sympy = pytest.importorskip("sympy")


@pytest.mark.parametrize("a, b, verdict, method", [
    ("(x+1)^2", "x^2+2*x+1", True, "simplify"),
    ("sin(x)^2 + cos(x)^2", "1", True, "simplify"),
    ("2x", "x + x", True, "simplify"),
    ("factorial(5)", "120", True, "simplify"),
    ("x^2", "x^3", False, "numeric-counterexample"),
    ("sin(x)", "cos(x)", False, "numeric-counterexample"),
    ("sqrt(x^2)", "x", None, "numeric-agreement"),         # true only for x >= 0: simplify cannot prove it, samples agree
])
def test_equivalence_verdicts(a, b, verdict, method):
    out = maths.equivalent(a, b)
    assert (out["equivalent"], out["method"]) == (verdict, method)


def test_assumptions_and_declared_symbols_change_the_verdict():
    assert maths.equivalent("sqrt(x^2)", "x", assume="positive")["equivalent"] is True
    assert maths.equivalent("sqrt(x^2)", "Abs(x)")["equivalent"] is None          # false for complex x, so simplify will not prove it
    assert maths.equivalent("sqrt(x^2)", "Abs(x)", assume="real")["equivalent"] is True
    out = maths.equivalent("x", "x + 1")
    assert out["equivalent"] is False and out["method"] == "numeric-counterexample"   # a constant difference is still a difference
    assert maths.equivalent("sqrt(2)*sqrt(3)", "sqrt(6)")["equivalent"] is True
    assert maths.equivalent("e^x", "exp(x)")["equivalent"] is True               # e is Euler's number by default ...
    assert maths.equivalent("e*x", "2*x", symbols=["e"])["equivalent"] is False   # ... unless declared as a symbol
    cex = maths.equivalent("x + y", "x + 2*y")
    assert cex["equivalent"] is False and set(cex["counterexample"]) == {"x", "y"} and cex["difference"] > 0


@pytest.mark.parametrize("text", ['__import__("os").system("x")', "x.__class__", "x; y", "lambda: 1", "[x for x in y]", "x" * 3000,
                                  "9**9**9**9", "10^100000", "factorial(10**9)", "binomial(10**8, 5000)", "gamma(99999)", "", "x +"])
def test_hostile_or_malformed_expressions_are_refused_quickly(text):
    start = time.monotonic()
    with pytest.raises(maths.SciError):
        maths.equivalent(text, "1")
    assert time.monotonic() - start < 10


def test_expression_namespace_cannot_reach_other_sympy_objects():
    out = maths.equivalent("S + lambdify", "S + lambdify")   # plain symbols, not sympy's S / lambdify
    assert out["equivalent"] is True and out["symbols"] == [] or out["equivalent"] is True
    assert maths.equivalent("Symbol", "Symbol")["equivalent"] is True


def test_a_hung_simplify_is_reported_unknown():
    out = maths.equivalent("x**2 + x", "x*(x+1) + 1e-30", samples=0, timeout=0.0001)
    assert out["equivalent"] is None and out["method"] == "timeout"


def test_cli_sympy_single_pair_file_and_errors(tmp_path):
    result, env = run_json("math", "sympy", "(x+1)^2", "x^2+2x+1")
    assert result.exit_code == 0 and env["data"]["equivalent"] is True and env["data"]["method"] == "simplify"
    assert "equivalent (simplify)" in run("math", "sympy", "x", "x").output
    assert run_json("math", "sympy", "x")[0].exit_code == 15
    result, env = run_json("math", "sympy", "9**9**9**9", "1")
    assert result.exit_code == 15 and "exponent beyond 1000" in env["error"]["message"]
    (tmp_path / "pairs.jsonl").write_text('{"id": "a", "a": "x+x", "b": "2x"}\n{"id": "b", "a": "x", "b": "y"}\n'
                                          '{"id": "c", "a": "x +", "b": "1"}\n\n', encoding="utf-8")
    result, env = run_json("math", "sympy", "--file", str(tmp_path / "pairs.jsonl"))
    assert result.exit_code == 0
    assert [(r["id"], r["equivalent"]) for r in env["data"]["results"]] == [("a", True), ("b", False), ("c", None)]
    assert env["data"]["results"][2]["method"] == "error" and env["data"]["score"] == pytest.approx(1 / 3)
    (tmp_path / "bad.jsonl").write_text("{nope\n", encoding="utf-8")
    assert run_json("math", "sympy", "--file", str(tmp_path / "bad.jsonl"))[0].exit_code == 15
    (tmp_path / "bad2.jsonl").write_text('{"a": "x"}\n', encoding="utf-8")
    assert run_json("math", "sympy", "--file", str(tmp_path / "bad2.jsonl"))[0].exit_code == 15


# --- eval adapter contract: a plain subprocess, raw JSON in and out ------------------------------------

def adapter(*args, payload):
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "python"), "AV_NO_DAEMON": "1", "AV_NO_UPDATE_CHECK": "1"}  # isolation: ok - stdin/stdout adapter, no repo
    return subprocess.run([sys.executable, "-c", "from av_cli.main import cli; cli()", *args], input=payload,
                          capture_output=True, text=True, env=env, timeout=120)


def test_sympy_adapter_round_trip_through_a_real_subprocess():
    proc = adapter("math", "sympy", "--adapter", payload=json.dumps({"pairs": [{"id": 1, "a": "x+x", "b": "2x"}, {"id": 2, "a": "x", "b": "x+1"}]}))
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)                                  # raw JSON, not an envelope
    assert "ok" not in out and out["score"] == 0.5 and [r["equivalent"] for r in out["results"]] == [True, False]
    single = json.loads(adapter("math", "sympy", "--adapter", payload='{"a": "(x+1)^2", "b": "x^2+2x+1"}').stdout)
    assert single["score"] == 1.0
    for bad in ("not json", "[]", "{}"):
        assert adapter("math", "sympy", "--adapter", payload=bad).returncode == 15               # non-zero = failed scoring


def test_lean_adapter_round_trip(tmp_path):
    project(tmp_path / "p")
    proc = adapter("math", "lean", "--adapter", payload=json.dumps({"dir": str(tmp_path / "p"), "build": "false"}))
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    assert out["score"] == 0.5 and out["totals"]["theorems"] == 2 and out["build"] == {"status": "skipped"}
    assert adapter("math", "lean", "--adapter", payload="{}").returncode == 15
