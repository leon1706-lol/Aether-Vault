"""Remaining branches of scripts/release_gate.py: missing files, live GitHub calls, the polling loop, the CLI."""
import importlib.util
import json
import subprocess
import sys
import urllib.error
from pathlib import Path


_spec = importlib.util.spec_from_file_location("release_gate_more", Path(__file__).resolve().parents[1] / "scripts" / "release_gate.py")
rg = importlib.util.module_from_spec(_spec)
sys.modules["release_gate_more"] = rg
_spec.loader.exec_module(rg)


def test_missing_files_fail_cleanly(tmp_path):
    ok, msg = rg.check_perf_history_has_tag(tmp_path, "v1.0.0")
    assert not ok
    assert rg.check_changelog_latest_entry(tmp_path)[0] is False
    assert rg.check_benchmarks_captured_sha_is_an_ancestor(tmp_path, "v1.0.0") == (False, f"{tmp_path / 'development' / 'BENCHMARKS.md'} does not exist")


def test_a_first_tag_is_always_minor_and_has_nothing_to_compare(tmp_path, monkeypatch):
    monkeypatch.setattr(rg, "_previous_tag", lambda root, tag: None)
    assert rg._is_minor_or_above(tmp_path, "v1.0.0") is True
    ok, msg = rg.check_benchmarks_fresh_on_minor(tmp_path, "v1.0.0")
    assert ok and "no previous tag" in msg


def test_fresh_on_minor_needs_a_readable_benchmarks_file(tmp_path, monkeypatch):
    monkeypatch.setattr(rg, "_previous_tag", lambda root, tag: "v0.9.0")
    ok, msg = rg.check_benchmarks_fresh_on_minor(tmp_path, "v1.0.0")
    assert not ok and "does not exist" in msg
    (tmp_path / "development").mkdir()
    (tmp_path / "development" / "BENCHMARKS.md").write_text("no capture line", encoding="utf-8")
    ok, msg = rg.check_benchmarks_fresh_on_minor(tmp_path, "v1.0.0")
    assert not ok and "has no" in msg


def test_sync_check_fails_on_missing_or_header_less_changelog(tmp_path):
    ok, msg = rg.check_changelog_versioning_sync(tmp_path, "v1.2.0")
    assert not ok and "does not exist" in msg
    (tmp_path / "development").mkdir()
    (tmp_path / "development" / "CHANGELOG.md").write_text("nothing", encoding="utf-8")
    ok, msg = rg.check_changelog_versioning_sync(tmp_path, "v1.2.0")
    assert not ok and "no release entries" in msg


def test_sync_check_requires_the_versioning_section_on_a_minor(tmp_path, monkeypatch):
    monkeypatch.setattr(rg, "_is_minor_or_above", lambda root, tag: True)
    (tmp_path / "development").mkdir()
    (tmp_path / "development" / "CHANGELOG.md").write_text("## Phase 1 — x (v1.2.0)\n", encoding="utf-8")
    (tmp_path / "VERSIONING.md").write_text("## v9.9.9\n", encoding="utf-8")
    ok, msg = rg.check_changelog_versioning_sync(tmp_path, "v1.2.0")
    assert not ok and "VERSIONING.md has no" in msg


class _Resp:
    def __init__(self, body, link=""):
        self.body, self.headers = body, {"Link": link}

    def read(self):
        return json.dumps(self.body).encode()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_live_required_contexts_reads_the_api(monkeypatch):
    seen = {}

    def fake_open(req, timeout):
        seen["auth"] = req.get_header("Authorization")
        return _Resp({"contexts": ["a", "b"]})

    monkeypatch.setattr("urllib.request.urlopen", fake_open)
    assert rg._fetch_required_contexts_live("o/r", "tok") == ["a", "b"]
    assert seen["auth"] == "Bearer tok"
    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout: _Resp({"contexts": []}))
    assert rg._fetch_required_contexts_live("o/r", None) is None


def test_live_required_contexts_swallows_network_errors(monkeypatch):
    def boom(req, timeout):
        raise urllib.error.URLError("down")

    monkeypatch.setattr("urllib.request.urlopen", boom)
    assert rg._fetch_required_contexts_live("o/r", None) is None


def test_required_contexts_prefers_live_then_the_file_then_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(rg, "_fetch_required_contexts_live", lambda repo, tok: ["live"])
    assert rg._required_contexts(tmp_path, "o/r", None) == (["live"], "live branch-protection required_status_checks")
    monkeypatch.setattr(rg, "_fetch_required_contexts_live", lambda repo, tok: None)
    contexts, source = rg._required_contexts(tmp_path, "o/r", None)
    assert contexts == [] and "neither" in source


def test_check_runs_are_paginated_and_errors_reported(monkeypatch):
    pages = iter([
        _Resp({"check_runs": [{"name": "a"}]}, link='<https://api.github.com/next>; rel="next", <x>; rel="last"'),
        _Resp({"check_runs": [{"name": "b"}]}),
    ])
    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout: next(pages))
    runs, err = rg._fetch_all_check_runs("o/r", "v1", "tok")
    assert err is None and [r["name"] for r in runs] == ["a", "b"]

    def boom(req, timeout):
        raise urllib.error.URLError("down")

    monkeypatch.setattr("urllib.request.urlopen", boom)
    runs, err = rg._fetch_all_check_runs("o/r", "v1", None)
    assert runs is None and "could not query" in err


def test_required_checks_green_without_any_list_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(rg, "_required_contexts", lambda *a: ([], "nowhere"))
    ok, msg = rg.check_required_checks_green("o/r", "v1", None, tmp_path)
    assert not ok and "could not resolve" in msg


def test_required_checks_green_polls_until_done_or_timeout(tmp_path, monkeypatch):
    monkeypatch.setattr(rg, "_required_contexts", lambda *a: (["t"], "file"))
    sleeps = []
    pending = ([{"name": "t", "status": "in_progress"}], None)
    done = ([{"name": "t", "status": "completed", "conclusion": "success"}], None)
    answers = iter([pending, done])
    ok, msg = rg.check_required_checks_green("o/r", "v1", None, tmp_path, sleep_fn=sleeps.append, fetch_fn=lambda: next(answers))
    assert ok and sleeps == [30]
    ok, msg = rg.check_required_checks_green("o/r", "v1", None, tmp_path, timeout_seconds=-1, sleep_fn=sleeps.append, fetch_fn=lambda: pending)
    assert not ok and "timed out" in msg
    ok, msg = rg.check_required_checks_green("o/r", "v1", None, tmp_path, sleep_fn=sleeps.append, fetch_fn=lambda: (None, "api down"))
    assert (ok, msg) == (False, "api down")


def test_stack_free_suite_reports_both_outcomes(tmp_path, monkeypatch):
    out = "\n".join(f"line {i}" for i in range(30))
    monkeypatch.setattr(rg.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, out, ""))
    ok, msg = rg.run_stack_free_suite(tmp_path)
    assert ok and "passed" in msg and "line 29" in msg and "line 1\n" not in msg
    monkeypatch.setattr(rg.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 3, out, ""))
    ok, msg = rg.run_stack_free_suite(tmp_path)
    assert not ok and "exit 3" in msg


def test_write_report_marks_failures_and_escapes_cells(tmp_path):
    path = tmp_path / "r.md"
    rg.write_report(path, "v1", [("a", (True, "fine")), ("b", (False, "x|y\nz"))])
    text = path.read_text(encoding="utf-8")
    assert "✅ PASS" in text and "❌ FAIL" in text and "x\\|y<br>z" in text and "Overall: FAILED" in text


def _patch_checks(monkeypatch, ok=True):
    result = (ok, "detail")
    for name in ("check_perf_history_has_tag", "check_benchmarks_captured_sha_is_an_ancestor", "check_benchmarks_fresh_on_minor",
                 "check_changelog_versioning_sync"):
        monkeypatch.setattr(rg, name, lambda *a, _r=result, **k: _r)
    monkeypatch.setattr(rg, "check_changelog_latest_entry", lambda *a: result)
    monkeypatch.setattr(rg, "run_stack_free_suite", lambda *a: result)
    monkeypatch.setattr(rg, "check_required_checks_green", lambda *a, **k: result)


def test_main_passes_and_writes_a_report(tmp_path, monkeypatch, capsys):
    _patch_checks(monkeypatch)
    monkeypatch.setattr(rg, "check_driver_release", lambda *a, **k: (True, "detail"))
    report = tmp_path / "gate.md"
    monkeypatch.setattr(sys, "argv", ["gate", "--tag", "v1.0.0", "--repo-root", str(tmp_path), "--report", str(report)])
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    assert rg.main() == 0
    assert "Release gate PASSED" in capsys.readouterr().out and report.is_file()


def test_main_fails_when_any_check_fails_and_can_skip_slow_ones(tmp_path, monkeypatch, capsys):
    _patch_checks(monkeypatch, ok=False)
    monkeypatch.setattr(sys, "argv", ["gate", "--tag", "v1.0.0", "--repo-root", str(tmp_path), "--skip-tests", "--skip-gh-check"])
    assert rg.main() == 1
    out = capsys.readouterr().out
    assert "Release gate FAILED" in out and "stack-free" not in out
