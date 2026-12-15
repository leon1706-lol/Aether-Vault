"""scripts/memory_gate.py and scripts/daemon_soak.py: budget math, the gate's exit codes, and the soak loop on fake clocks."""
import importlib.util
import json
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _load(name):
    spec = importlib.util.spec_from_file_location(f"_t_{name}", SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gate = _load("memory_gate")
soak_mod = _load("daemon_soak")
BASE = {"label": "base", "scenarios": {"a": {"peak_rss_mb": 30.0}, "b": {"peak_rss_mb": 100.0}, "c": {"peak_rss_mb": None}}}


def test_budgets_scale_the_baseline_and_skip_unmeasured_rows():
    budgets = gate.make_budgets(BASE, factor=2.0, slack_mb=10.0)
    assert budgets["scenarios"] == {"a": 70.0, "b": 210.0} and budgets["from_label"] == "base"


def test_evaluate_reports_over_budget_and_missing_scenarios():
    budgets = {"scenarios": {"a": 50.0, "b": 50.0, "z": 5.0, "n": 5.0}}
    board = {"scenarios": {"a": {"peak_rss_mb": 40.0}, "b": {"peak_rss_mb": 60.0}, "n": {"peak_rss_mb": None}}}
    failures, missing = gate.evaluate(board, budgets)
    assert failures == ["b: peak 60.0 MB exceeds its 50.0 MB budget"] and missing == ["n", "z"]


def test_gate_cli_writes_budgets_then_passes_and_fails(tmp_path, capsys):
    base = tmp_path / "base.json"
    base.write_text(json.dumps(BASE))
    budgets = tmp_path / "budgets.json"
    assert gate.main(["--write-budgets", str(base), "--budgets", str(budgets)]) == 0
    assert json.loads(budgets.read_text())["scenarios"]["a"] == 92.0
    fresh = tmp_path / "fresh.json"
    fresh.write_text(json.dumps({"scenarios": {"a": {"peak_rss_mb": 31.0}}}))
    assert gate.main(["--scoreboard", str(fresh), "--budgets", str(budgets)]) == 0
    assert "not measured: b" in capsys.readouterr().out
    fresh.write_text(json.dumps({"scenarios": {"a": {"peak_rss_mb": 500.0}}}))
    assert gate.main(["--scoreboard", str(fresh), "--budgets", str(budgets)]) == 1
    assert "FAIL a:" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        gate.main(["--budgets", str(budgets)])


def test_the_committed_budgets_file_is_valid_and_covers_the_core_scenarios():
    budgets = json.loads(gate.BUDGETS.read_text(encoding="utf-8"))
    assert budgets["schema"] == gate.SCHEMA
    assert {"status_cold", "add_small_files", "commit"} <= set(budgets["scenarios"])


class _Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, s):
        self.now += s


def _run(readings, **kw):
    clock, it, calls = _Clock(), iter(readings), []
    result = soak_mod.soak(lambda: next(it), calls.append, duration_s=30, interval_s=10, trim_wait_s=5,
                           max_growth_mb=kw.get("growth", 20.0), clock=clock, sleep=clock.sleep)
    return result, calls


def test_soak_passes_when_idle_memory_returns_near_the_baseline():
    result, calls = _run([30, 50, 60, 55, 33])  # baseline, three busy samples, idle
    assert result["ok"] and result["samples"] == 3 and result["peak_mb"] == 60 and calls == [0, 1, 2]


def test_soak_fails_when_idle_memory_stays_high_or_is_unreadable():
    assert not _run([30, 50, 60, 55, 90])[0]["ok"]
    unreadable, _ = _run([None, None, None, None, None])
    assert not unreadable["ok"] and unreadable["peak_mb"] is None


def test_soak_cli_validates_arguments_and_reports(tmp_path, capsys):
    with pytest.raises(SystemExit):
        soak_mod.main([])
    out = tmp_path / "r.json"
    ok = {"baseline_mb": 1, "idle_mb": 2, "peak_mb": 3, "samples": 4, "ok": True}
    assert soak_mod.main(["--minutes", "1", "--out", str(out)], runner=lambda a, av: ok) == 0
    assert json.loads(out.read_text())["samples"] == 4 and "ok" in capsys.readouterr().out
    assert soak_mod.main(["--hours", "1"], runner=lambda a, av: {**ok, "ok": False}) == 1
