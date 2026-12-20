"""`av benchmark --lite`: options, budget check and report (the measuring itself is stubbed; a tiny real run is last)."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from benchmarks import lite as bench

from .conftest import needs_main

pytestmark = needs_main  # `av benchmark` is a Main command

VALUES = {name: 1.0 for name in bench.METRICS}


@pytest.fixture(autouse=True)
def this_checkout(no_real_docker, monkeypatch):
    """The command looks for benchmarks/ in the source checkout."""
    from python.av_cli import main

    monkeypatch.setattr(main, "_find_source_root", lambda: bench.ROOT)


@pytest.fixture
def stubbed(monkeypatch):
    calls = []
    monkeypatch.setattr(bench, "run", lambda runs, venv: calls.append((runs, venv)) or dict(VALUES))
    monkeypatch.setattr(bench, "load_budgets",
                        lambda: {"machine": "a desk", "budgets": {"restore_s": 3, "add_commit_s": 0.5}})
    return calls


def test_report_check_and_snapshot(stubbed, av, tmp_path):
    out = av("benchmark", "--lite", "--repeat", "2").output
    assert "| add_commit_s | 1.0 s | 0.5 |" in out and "a desk" in out and stubbed == [(2, None)]
    error = av.json("benchmark", "--lite", "--check", "--venv", str(tmp_path), code=15)["error"]
    assert error["data"]["over_budget"] == ["add_commit_s: 1.0 s > 0.5"] and stubbed[-1] == (5, tmp_path)
    snapshot = tmp_path / "lite.json"
    data = av.json("benchmark", "--lite", "--check", "--record-only", "--save-json", str(snapshot))["data"]
    assert json.loads(snapshot.read_text()) == data and data["values"] == VALUES


def test_lite_only_options_are_refused_without_lite(av):
    assert "go with --lite" in av.json("benchmark", "--check", code=15)["error"]["message"]


def test_the_budget_file_names_every_metric():
    budgets = json.loads(bench.BUDGETS.read_text(encoding="utf-8"))
    assert set(budgets["budgets"]) == set(bench.METRICS) - set() and budgets["machine"]


def test_a_small_real_run(tmp_path):
    """The workloads at a thousandth of their size, against this checkout's install."""
    venv = Path(sys.executable).parent.parent
    if not (venv / ("Scripts/av.exe" if os.name == "nt" else "bin/av")).is_file():
        pytest.skip("needs a virtualenv with the av command")
    values = bench.run(1, venv, scale=0.002)
    assert set(values) == set(bench.METRICS) and values["peak_rss_mb"] > 5 and values["extra_processes"] == 0
