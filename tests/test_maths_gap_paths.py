"""maths domain: OS errors from the Lean build, missing sympy, expression guards and the equivalence timeout paths."""
import subprocess
import sys

import pytest

from python.av_areas.research.service import maths
from python.av_engine.sci.formats import MissingExtra, SciError

sp = pytest.importorskip("sympy")


def test_lean_build_reports_unavailable_when_the_binary_cannot_start(tmp_path, monkeypatch):
    (tmp_path / "lakefile.lean").write_text("")
    monkeypatch.setattr(maths.shutil, "which", lambda name: "/bin/lake" if name == "lake" else None)

    def boom(*a, **k):
        raise OSError("cannot exec")

    monkeypatch.setattr(maths.subprocess, "run", boom)
    result = maths.lean_build(tmp_path, timeout=5, required=False)
    assert result == {"status": "unavailable", "detail": "cannot exec"}
    assert subprocess is not None


def test_missing_sympy_is_a_missing_extra(monkeypatch):
    monkeypatch.setitem(sys.modules, "sympy", None)
    with pytest.raises(MissingExtra):
        maths._sympy()


def test_parse_expression_guards(monkeypatch):
    with pytest.raises(SciError, match="too long"):
        maths.parse_expression("a" * 30 + " + 1", None, [])
    with monkeypatch.context() as patch:
        patch.setattr(sp.Add, "doit", lambda self, **k: (_ for _ in ()).throw(ArithmeticError("boom")))
        with pytest.raises(SciError, match="cannot evaluate"):
            maths.parse_expression("x + 1", None, [])
    big = sp.Add(*[sp.Symbol(f"x{i}") * 2 for i in range(1500)], evaluate=False)
    with pytest.raises(SciError, match="too large"):
        maths._guard_size(sp, big, "text")
    with pytest.raises(SciError, match="numeric power"):
        maths.parse_expression("2^5000", None, [])
    with pytest.raises(SciError, match="refused"):
        maths.parse_expression("factorial(1500)", None, [])
    with pytest.raises(SciError, match="beyond 1000"):
        maths._guard_size(sp, sp.Function("gamma")(sp.Integer(5000)), "gamma(5000)")


def test_with_timeout_propagates_errors_and_reports_hangs():
    import threading

    def boom():
        raise ValueError("inner")

    with pytest.raises(ValueError, match="inner"):
        maths._with_timeout(boom, 1.0)
    gate = threading.Event()
    assert maths._with_timeout(gate.wait, 0.05) == (False, None)
    gate.set()


def test_equivalence_skips_undefined_samples_and_reports_a_timeout(monkeypatch):
    result = maths.equivalent("1/(x-x)", "0", symbols=["x"], samples=3)
    assert result["equivalent"] is None
    monkeypatch.setattr(maths, "_with_timeout", lambda func, seconds: (False, None))
    out = maths.equivalent("1/(x-x)", "2/(x-x)", symbols=["x"], samples=2)
    assert out["method"] == "timeout"
