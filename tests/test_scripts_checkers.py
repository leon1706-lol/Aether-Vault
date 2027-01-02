"""scripts/check_eager_annotations.py, check_axioms.py, check_readme_test_freshness.py and run_benchmark_comparison.py."""
import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

import av_core.lean

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def load(name):
    spec = importlib.util.spec_from_file_location(f"cov_{name}", SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[f"cov_{name}"] = module
    spec.loader.exec_module(module)
    return module


eager = load("check_eager_annotations")
axioms = load("check_axioms")
fresh = load("check_readme_test_freshness")
bench = load("run_benchmark_comparison")


# ---- check_eager_annotations -------------------------------------------------

def _src(tmp_path, text, name="mod.py"):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def test_annotation_before_its_import_is_flagged(tmp_path):
    problems = eager.check_file(_src(tmp_path, "def f(p: Path):\n    pass\n\nfrom pathlib import Path\n"))
    assert len(problems) == 1 and "'Path'" in problems[0]


def test_annotation_after_its_import_or_definition_is_fine(tmp_path):
    text = "from pathlib import Path\nimport os.path\nclass A: pass\nB = int\n\ndef f(p: Path, a: A, b: B) -> os.path.X: pass\nasync def g(*args: A, **kw: B) -> None: pass\n"
    assert eager.check_file(_src(tmp_path, text)) == []


def test_future_annotations_defer_everything(tmp_path):
    assert eager.check_file(_src(tmp_path, "from __future__ import annotations\ndef f(p: Nope): pass\n")) == []


def test_builtins_are_always_available(tmp_path):
    assert eager.check_file(_src(tmp_path, "def f(a: int, b: list[str]) -> dict: pass\n")) == []


def test_star_import_surface_counts_as_available(tmp_path):
    (tmp_path / "core.py").write_text(
        "import json\nfrom pathlib import Path\nfrom . import helper\nfrom __future__ import annotations\nfrom typing import Any as Anything\n"
        "def public(): pass\ndef _private(): pass\nasync def apublic(): pass\nclass Klass: pass\nCONST = 1\n_HIDDEN = 2\nimport _skipped\n",
        encoding="utf-8")
    cmd = _src(tmp_path, "from .core import *\n\ndef f(p: Path, k: Klass, a: Anything, j: json) -> CONST: pass\n", "cmd.py")
    assert eager.check_file(cmd) == []
    assert any("'_private'" in p for p in eager.check_file(_src(tmp_path, "from .core import *\ndef f(p: _private): pass\n", "cmd2.py")))


def test_star_surface_edge_cases(tmp_path):
    import ast

    node = ast.parse("from .missing import *").body[0]
    assert eager._star_surface(node, tmp_path / "x.py") == set()
    absolute = ast.parse("from os import *").body[0]
    assert eager._star_surface(absolute, tmp_path / "x.py") == set()
    bare = ast.parse("from . import *").body[0]
    assert eager._star_surface(bare, tmp_path / "x.py") == set()
    (tmp_path / "broken.py").write_text("def (:\n", encoding="utf-8")
    assert eager._star_surface(ast.parse("from .broken import *").body[0], tmp_path / "x.py") == set()


def test_main_reports_problems_and_syntax_errors(tmp_path, monkeypatch, capsys):
    good = tmp_path / "good"
    good.mkdir()
    (good / "a.py").write_text("x = 1\n", encoding="utf-8")
    (good / "__pycache__").mkdir()
    (good / "__pycache__" / "skip.py").write_text("def (:\n", encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["prog", str(good)])
    assert eager.main() == 0
    assert "0 problem(s)" in capsys.readouterr().out
    bad = _src(tmp_path, "def (:\n", "syntax.py")
    worse = _src(tmp_path, "def f(p: Path): pass\nfrom pathlib import Path\n", "late.py")
    monkeypatch.setattr(sys, "argv", ["prog", str(bad), str(worse)])
    assert eager.main() == 1
    out = capsys.readouterr().out
    assert "SyntaxError" in out and "annotation uses 'Path'" in out


def test_main_defaults_to_the_tests_directory(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["prog"])
    monkeypatch.chdir(SCRIPTS.parent)
    assert eager.main() == 0


# ---- check_axioms --------------------------------------------------------------

LEAN = """namespace Outer
theorem first : True := trivial
namespace Inner
@[simp] protected theorem second : True := trivial
end Inner
section S
lemma third : True := trivial
end S
end Outer
mutual
theorem fourth : True := trivial
end
private theorem hidden : True := trivial
"""


def test_namespace_tracking_handles_nesting_sections_and_mutual():
    text = LEAN
    assert axioms.namespace_at(text, text.index("theorem first")) == "Outer"
    assert axioms.namespace_at(text, text.index("protected theorem second")) == "Outer.Inner"
    assert axioms.namespace_at(text, text.index("lemma third")) == "Outer"
    assert axioms.namespace_at(text, text.index("theorem fourth")) == ""


def test_theorems_lists_qualified_names_and_skips_generated_files(tmp_path):
    folder = tmp_path / "AetherVaultFormal"
    folder.mkdir()
    (folder / "A.lean").write_text(LEAN, encoding="utf-8")
    (folder / "GenCases.lean").write_text("theorem skipped : True := trivial\n", encoding="utf-8")
    assert axioms.theorems(tmp_path) == ["Outer.first", "Outer.Inner.second", "Outer.third", "fourth"]


def test_parse_axioms_reads_both_output_shapes():
    out = "'A.b' depends on axioms: [propext,\n Classical.choice]\n'C.d' does not depend on any axioms\n'it's' depends on axioms: [sorryAx]\n"
    found = axioms.parse_axioms(out)
    assert found == {"A.b": {"propext", "Classical.choice"}, "C.d": set(), "it's": {"sorryAx"}}


def test_violations_flags_missing_extra_and_sorry():
    found = {"ok": {"propext"}, "extra": {"propext", "MyAxiom"}, "sorry": {"sorryAx"}}
    problems = axioms.violations(found, ["ok", "extra", "sorry", "absent"])
    assert any("absent: Lean printed nothing" in p for p in problems)
    assert any("extra rests on ['MyAxiom']" in p for p in problems)
    assert any("sorry uses sorry" in p for p in problems)
    assert not any(p.startswith("ok") for p in problems)


def test_violations_tolerates_named_native_decide(monkeypatch):
    monkeypatch.setitem(axioms.ALLOWED_NATIVE, "n", "reason")
    found = {"n": {"propext", "Lean.ofReduceBool", "n._native.native_decide.ax_1_2"}}
    assert axioms.violations(found, ["n"]) == []


def test_env_and_lake_resolution(monkeypatch, tmp_path):
    monkeypatch.setenv("AV_ELAN_HOME", str(tmp_path))
    assert axioms.lake_env is av_core.lean.lake_env and axioms.lake_env()["ELAN_HOME"] == str(tmp_path)
    monkeypatch.setattr("shutil.which", lambda name: None)
    assert axioms._lake() == str(tmp_path / "bin" / "lake")
    monkeypatch.delenv("AV_ELAN_HOME")
    assert axioms._lake() == "lake"
    monkeypatch.setattr("shutil.which", lambda name: "/x/lake")
    assert axioms._lake() == "/x/lake"


def test_main_list_prints_names(monkeypatch, capsys):
    monkeypatch.setattr(axioms, "theorems", lambda *a: ["a.b", "c.d"])
    assert axioms.main(["--list"]) == 0
    assert capsys.readouterr().out.split() == ["a.b", "c.d"]


@pytest.mark.parametrize("stdout,code,expected", [
    ("'a.b' depends on axioms: [propext]\n", 0, 0),
    ("", 0, 1),
    ("'a.b' depends on axioms: [propext]\n", 1, 1),
])
def test_main_runs_lean_and_judges_the_output(monkeypatch, tmp_path, capsys, stdout, code, expected):
    monkeypatch.setattr(axioms, "FORMAL", tmp_path)
    monkeypatch.setattr(axioms, "theorems", lambda *a: ["a.b"])
    monkeypatch.setattr(axioms, "_lake", lambda: "lake")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, code, stdout, ""))
    assert axioms.main([]) == expected
    assert not (tmp_path / "AxiomProbe.lean").exists()


# ---- check_readme_test_freshness ------------------------------------------------

def test_pytest_summary_parsing():
    assert fresh._parse_pytest_summary("== \x1b[32m10 passed\x1b[0m, 2 failed, 1 error in 3s") == (10, 13)
    assert fresh._parse_pytest_summary("5 passed in 1s") == (5, 5)
    both = "90 passed, 3 skipped in 70.1s\nsome output\n== 10 passed, 1 failed in 9.0s (0:00:09) ==\n"
    assert fresh._parse_pytest_summary(both) == (100, 101)
    assert fresh._parse_pytest_summary("nothing") is None


def _fresh_env(monkeypatch, tmp_path, readme, tests_readme, files=3):
    for i in range(files):
        (tmp_path / f"test_{i}.py").write_text("", encoding="utf-8")
    (tmp_path / "README.md").write_text(readme, encoding="utf-8")
    (tmp_path / "TR.md").write_text(tests_readme, encoding="utf-8")
    monkeypatch.setattr(fresh, "TESTS_DIR", tmp_path)
    monkeypatch.setattr(fresh, "README_PATH", tmp_path / "README.md")
    monkeypatch.setattr(fresh, "TESTS_README_PATH", tmp_path / "TR.md")


def _run_fresh(monkeypatch, tmp_path, log_text):
    log = tmp_path / "pytest.log"
    log.write_text(log_text, encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["prog", str(log)])
    return fresh.main()


def test_fresh_main_accepts_matching_counts(monkeypatch, tmp_path, capsys):
    _fresh_env(monkeypatch, tmp_path, "~1,000-test suite across 3 files\n1,000 tests across 3 files\n", "1,000 tests across 3 files")
    assert _run_fresh(monkeypatch, tmp_path, "1000 passed in 9s") == 0
    assert "OK" in capsys.readouterr().out


def test_fresh_main_reports_drift(monkeypatch, tmp_path, capsys):
    _fresh_env(monkeypatch, tmp_path, "5-test suite across 9 files\nnothing here\n", "7 tests across 3 files")
    assert _run_fresh(monkeypatch, tmp_path, "10 passed") == 1
    out = capsys.readouterr().out
    assert "says 5 tests" in out and "says 9 test files" in out and "not found" in out and "says 7 tests" in out


def test_fresh_main_usage_and_log_errors(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(sys, "argv", ["prog"])
    assert fresh.main() == 2
    monkeypatch.setattr(sys, "argv", ["prog", str(tmp_path / "missing.log")])
    assert fresh.main() == 1
    _fresh_env(monkeypatch, tmp_path, "", "")
    assert _run_fresh(monkeypatch, tmp_path, "no summary") == 1
    assert "log not found" in capsys.readouterr().err


# ---- run_benchmark_comparison ----------------------------------------------------

def test_fmt():
    assert bench._fmt(None, "add") == "not installed"
    assert bench._fmt({"add": 1.26}, "add") == "1.3 ms"


def test_time_call_runs_a_process(tmp_path):
    assert bench._time_call([sys.executable, "-c", "pass"], tmp_path) > 0


def test_bench_functions_skip_missing_tools(monkeypatch):
    monkeypatch.setattr(bench.shutil, "which", lambda name: None)
    assert bench.bench_av() is None and bench.bench_git_lfs() is None and bench.bench_dvc() is None


def test_bench_av_reads_the_probes(monkeypatch):
    monkeypatch.setattr(bench.shutil, "which", lambda name: "/x/av")
    monkeypatch.setattr(bench.speedcheck, "run_av_cli_probes", lambda *a, **k: [("av init", 1.0), ("av add .", 2.0), ("av commit", 3.0)])
    assert bench.bench_av() == {"init": 1.0, "add": 2.0, "commit": 3.0}


def test_git_lfs_and_dvc_benchmarks_time_every_step(monkeypatch):
    calls = []
    monkeypatch.setattr(bench.shutil, "which", lambda name: f"/x/{name}")
    monkeypatch.setattr(bench, "_populate_fixture", lambda root: [(root / "model_0.bin").write_bytes(b"x")])
    monkeypatch.setattr(bench, "_time_call", lambda args, cwd: calls.append(args[1:3]) or 1.0)
    monkeypatch.setattr(bench.subprocess, "run", lambda *a, **k: None)
    assert bench.bench_git_lfs() == {"init": 3.0, "add": 1.0, "commit": 1.0}
    assert bench.bench_dvc() == {"init": 2.0, "add": 2.0, "commit": 1.0}
    assert ["lfs", "install"] in calls


def test_dvc_needs_git_and_dvc(monkeypatch):
    monkeypatch.setattr(bench.shutil, "which", lambda name: None if name == "git" else "/x/dvc")
    assert bench.bench_dvc() is None and bench.bench_git_lfs() is None


def test_main_prints_a_markdown_table(monkeypatch, capsys):
    monkeypatch.setattr(bench, "bench_av", lambda: {"init": 1.0, "add": 2.0, "commit": 3.0})
    monkeypatch.setattr(bench, "bench_git_lfs", lambda: None)
    monkeypatch.setattr(bench, "bench_dvc", lambda: None)
    bench.main()
    out = capsys.readouterr().out
    assert "| Operation | Aether-Vault | Git LFS | DVC |" in out and "not installed" in out and "1.0 ms" in out
