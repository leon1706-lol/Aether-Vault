"""scripts/test_badge.py and scripts/coverage_badge.py: thresholds, the failed-tests rule and the endpoint JSON shape."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _junit(tmp_path, tests, failures=0, errors=0, skipped=0):
    path = tmp_path / "junit.xml"
    path.write_text(f'<testsuites><testsuite tests="{tests}" failures="{failures}" errors="{errors}" skipped="{skipped}"/></testsuites>', encoding="utf-8")
    return path


@pytest.mark.parametrize("percent,color", [(95, "brightgreen"), (90, "brightgreen"), (89.9, "green"), (80, "green"), (79, "yellow"),
                                             (70, "yellow"), (69, "red"), (0, "red")])
def test_coverage_colors_at_thresholds(percent, color):
    assert _load("coverage_badge").badge(percent)["color"] == color


def test_coverage_badge_file_is_a_shields_endpoint(tmp_path):
    cov = tmp_path / "coverage.json"
    cov.write_text(json.dumps({"totals": {"percent_covered": 85.4, "covered_lines": 854, "num_statements": 1000}}), encoding="utf-8")
    out = tmp_path / "site" / "badges" / "coverage.json"
    assert _load("coverage_badge").main([str(cov), "--badge", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8")) == {"schemaVersion": 1, "label": "coverage", "message": "85%", "color": "green"}


def test_test_badge_counts_and_turns_red_on_any_failure(tmp_path):
    mod = _load("test_badge")
    assert mod.counts(_junit(tmp_path, 10, skipped=2)) == {"tests": 10, "failed": 0, "skipped": 2, "passed": 8}
    assert mod.badge({"tests": 10, "failed": 0, "skipped": 2, "passed": 8}) == {"schemaVersion": 1, "label": "tests", "message": "8/8 passing", "color": "brightgreen"}
    red = mod.badge(mod.counts(_junit(tmp_path, 10, failures=1, errors=1)))
    assert red["color"] == "red" and red["message"] == "8/10 passing"
    out = tmp_path / "b" / "tests.json"
    assert mod.main([str(_junit(tmp_path, 3)), "--badge", str(out)]) == 0 and json.loads(out.read_text(encoding="utf-8"))["message"] == "3/3 passing"


def test_unreadable_inputs_exit_nonzero(tmp_path):
    assert _load("test_badge").main([str(tmp_path / "missing.xml")]) == 1
    assert _load("coverage_badge").main([str(tmp_path / "missing.json")]) == 1
