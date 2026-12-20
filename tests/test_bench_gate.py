"""scripts/bench_gate.py: a row fails the gate only when two captures both regress past the threshold."""
from __future__ import annotations

import importlib.util
import json
import runpy
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "bench_gate.py"
spec = importlib.util.spec_from_file_location("bench_gate", SCRIPT)
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)

BASE = {"commit": {"push": 100.0, "add": 50.0, "gone": 10.0}, "clone": {"cold": 200.0}}


def test_one_slow_capture_is_noise():
    first = {"commit": {"push": 130.0}}
    confirm = {"commit": {"push": 101.0}}
    assert gate.confirmed_regressions(BASE, first, BASE, confirm) == []


def test_two_slow_captures_are_a_regression():
    first = {"commit": {"push": 130.0, "add": 50.0}}
    confirm = {"commit": {"push": 125.0, "add": 52.0}}
    found = gate.confirmed_regressions(BASE, first, BASE, confirm)
    assert [(r["benchmark"], r["operation"]) for r in found] == [("commit", "push")]


def test_rows_missing_or_not_numeric_are_ignored():
    first = {"commit": {"push": 300.0, "new": 5.0, "add": "n/a"}, "other": {"x": 1.0}}
    confirm = {"commit": {"push": 300.0}}
    assert [r["operation"] for r in gate.confirmed_regressions(BASE, first, BASE, confirm)] == ["push"]
    assert gate.ratios({"a": {"b": 0}}, {"a": {"b": 5.0}}) == {}


def test_a_slower_runner_slows_both_sides():
    slower = {"commit": {"push": 250.0}}
    assert gate.confirmed_regressions(slower, slower, slower, slower) == []
    one_bad_pair = gate.confirmed_regressions(BASE, {"commit": {"push": 200.0}}, slower, slower)
    assert one_bad_pair == []


def test_threshold_is_adjustable():
    first = confirm = {"commit": {"push": 130.0}}
    assert gate.confirmed_regressions(BASE, first, BASE, confirm, threshold=1.5) == []


def _write(tmp_path, name, data):
    path = tmp_path / name
    path.write_bytes(json.dumps(data).encode())
    return str(path)


def test_main_exit_codes(tmp_path, capsys):
    base = _write(tmp_path, "base.json", BASE)
    slow = _write(tmp_path, "slow.json", {"commit": {"push": 200.0}})
    fine = _write(tmp_path, "fine.json", {"commit": {"push": 100.0}})
    assert gate.main([base, fine, base, fine]) == 0 and "no row slower" in capsys.readouterr().out
    assert gate.main([base, slow, base, slow]) == 1 and "REGRESSION commit / push" in capsys.readouterr().out


def test_entry_point(tmp_path, monkeypatch):
    base = _write(tmp_path, "b.json", BASE)
    monkeypatch.setattr("sys.argv", ["bench_gate.py", base, base, base, base])
    with pytest.raises(SystemExit) as stop:
        runpy.run_path(str(SCRIPT), run_name="__main__")
    assert stop.value.code == 0
