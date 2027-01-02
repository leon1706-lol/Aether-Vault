"""devtools (README count sync, benchmark sync, lowmem runs) and the support bundle's diagnostic fallbacks."""
import json
import subprocess
import types

import pytest
from click.testing import CliRunner

from benchmarks.tool_runner import BenchmarkResult, Row
from python.av_cli import cmd_devtools, main
from python.av_cli.main import cli
from av_areas.accounts.service import support as support_service


def av(*args):
    return CliRunner().invoke(cli, list(args))


def noop_result(av_ms, lfs_ms):
    return BenchmarkResult("noop_status_speed", "No-op", "", ["av", "git-lfs"],
                           [Row("re-add unchanged", {"av": av_ms, "git-lfs": lfs_ms}, {})])


def test_test_count_sync_skips_missing_files_and_empty_runs(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "_find_source_root", lambda: tmp_path)
    cmd_devtools._update_readme_test_badge(0, 0)
    cmd_devtools._update_readme_test_badge(5, 0)
    (tmp_path / "README.md").write_text("5 tests across 1 files\n")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text("")
    (tmp_path / "tests" / "README.md").write_text("9 tests across 9 files\n")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: None)
    cmd_devtools._update_readme_test_badge(7, 1)
    assert (tmp_path / "README.md").read_text() == "8 tests across 1 files\n"
    assert (tmp_path / "tests" / "README.md").read_text() == "8 tests across 1 files\n"


def test_perf_ratio_sync_guards_and_both_directions(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "_find_source_root", lambda: tmp_path)
    cmd_devtools._sync_readme_benchmark_table([])
    cmd_devtools._sync_readme_benchmark_table([noop_result(None, 10.0)])
    cmd_devtools._sync_readme_benchmark_table([noop_result(10.0, 5.0)])
    other = BenchmarkResult("noop_status_speed", "No-op", "", ["av"], [Row("status", {"av": 1.0}, {})])
    cmd_devtools._sync_readme_benchmark_table([other])
    (tmp_path / "README.md").write_text("| No-Op | ~9x slower than Git LFS |\n| Cold Clone | ~3x slower than Git LFS |\n")
    cmd_devtools._sync_readme_benchmark_table([noop_result(10.0, 40.0)])
    text = (tmp_path / "README.md").read_text()
    assert "No-Op | ~4x faster than Git LFS" in text and "Cold Clone | ~3x slower" in text
    cmd_devtools._sync_readme_benchmark_table([noop_result(10.0, 30.0)])


def test_benchmark_displays_skip_files_that_do_not_exist(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "_find_source_root", lambda: tmp_path)
    cmd_devtools._sync_benchmark_displays([noop_result(1.0, 2.0)])
    assert not (tmp_path / "README.md").exists()


def test_lowmem_runs_refuse_extra_steps(monkeypatch):
    with pytest.raises(SystemExit) as stop:
        cmd_devtools._run_lowmem_suite(None, None, 100, False, True, False)
    assert stop.value.code == 2
    result = av("--output", "json", "test", "--lowmem", "--webui")
    assert result.exit_code == 15


def test_lowmem_run_reports_through_the_envelope(tmp_path, monkeypatch, capsys):
    from python.av_areas.system.service import lowmem as lowmem_tests

    summary = types.SimpleNamespace(passed=3, failed=0, errors=0, ok=True, resumed=0)
    monkeypatch.setattr(lowmem_tests, "run_lowmem", lambda *a, **k: (k["echo"]("a line"), summary)[1])
    monkeypatch.setattr(lowmem_tests, "summary_to_dict", lambda s: {"passed": 3})
    with pytest.raises(SystemExit) as stop:
        cmd_devtools._run_lowmem_suite(tmp_path, "-k x", 100, True, False, False)
    assert stop.value.code == 0
    envelope = json.loads(capsys.readouterr().out)
    assert envelope["data"]["log"] == "a line" and envelope["data"]["lowmem"]["min_free_mb"] == 100


@pytest.mark.parametrize("resumed, synced", [(0, [(3, 0)]), (2, [])])
def test_lowmem_syncs_readme_counts_only_after_a_fresh_run(tmp_path, monkeypatch, capsys, resumed, synced):
    from python.av_areas.system.service import lowmem as lowmem_tests

    summary = types.SimpleNamespace(passed=3, failed=0, errors=0, ok=True, resumed=resumed)
    monkeypatch.setattr(lowmem_tests, "run_lowmem", lambda *a, **k: summary)
    calls = []
    monkeypatch.setattr(main, "_update_readme_test_badge", lambda *counts: calls.append(counts))
    with pytest.raises(SystemExit):
        cmd_devtools._run_lowmem_suite(tmp_path, None, 100, False, False, False)
    assert calls == synced
    assert ("left unchanged" in capsys.readouterr().out) is bool(resumed)


def test_child_benchmark_process_outcomes(tmp_path, monkeypatch):
    from python.av_engine import sysres

    loader = lambda raw: []
    monkeypatch.setattr(sysres, "available_mb", lambda: 5000)
    monkeypatch.setattr(cmd_devtools.time, "sleep", lambda s: None)

    def child(args, capture_output=False, timeout=None):
        return types.SimpleNamespace(returncode=0, peak_rss_mb=None)

    monkeypatch.setattr(sysres, "run_measured", child)
    # exit 0 but no dump file is a failed row, with --no-daemon forwarded to the child.
    seen = []
    monkeypatch.setattr(sysres, "run_measured", lambda args, **k: (seen.append(args), child(args))[1])
    row = cmd_devtools._run_benchmark_in_subprocess("noop", ["av", "git-lfs"], 1, True, 100, True, loader)
    assert "--no-daemon" in seen[0] and "--vs" in seen[0] and "without results" in row.rows[0].notes["av"]

    def child_with_dump(args, capture_output=False, timeout=None):
        from pathlib import Path

        Path(args[args.index("--dump-results") + 1]).write_text("[]")
        return types.SimpleNamespace(returncode=0, peak_rss_mb=None)

    monkeypatch.setattr(sysres, "run_measured", child_with_dump)
    row = cmd_devtools._run_benchmark_in_subprocess("noop", ["av"], 1, False, 100, True, loader)
    assert "no results" in row.rows[0].notes["av"]
    monkeypatch.setattr(sysres, "available_mb", lambda: 1)
    monkeypatch.setattr(cmd_devtools.time, "sleep", lambda s: None)
    row = cmd_devtools._run_benchmark_in_subprocess("noop", ["av"], 1, False, 100, False, loader)
    assert "stayed below" in row.rows[0].notes["av"]


def test_support_bundle_survives_failing_probes(tmp_path, monkeypatch):
    def missing(*a, **k):
        raise FileNotFoundError("docker")

    monkeypatch.setattr(subprocess, "run", missing)
    assert support_service._optional(["docker"]) == "(unavailable: docker)"
    monkeypatch.undo()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    assert av("init", "--mode", "local", "--yes", "--no-repl").exit_code == 0
    from python.av_areas.system.service import speedcheck

    monkeypatch.setattr(speedcheck, "run_real_repo_probes", lambda *a: (_ for _ in ()).throw(RuntimeError("probe")))
    import requests

    monkeypatch.setattr(requests.Session, "get", lambda self, *a, **k: (_ for _ in ()).throw(requests.ConnectionError("down")))
    out = tmp_path / "bundle"
    result = av("support-bundle", str(out))
    assert result.exit_code == 0, result.output
    bundle = json.loads((out / "bundle.json").read_text())
    assert "error" in bundle["health"] and "error" in bundle["ready"]
    assert bundle["speed_probes"] == "(unavailable: probe)"


def test_support_bundle_refuses_to_write_a_raw_token(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    assert av("init", "--mode", "local", "--yes", "--no-repl").exit_code == 0
    cfg_path = tmp_path / ".av" / "config"
    cfg = json.loads(cfg_path.read_text())
    cfg["remote_api_token"] = "SECRET-TOKEN-VALUE"
    cfg_path.write_text(json.dumps(cfg))
    monkeypatch.setattr(support_service, "redact", lambda value: value)
    result = av("support-bundle", str(tmp_path / "b2"))
    assert result.exit_code != 0 and "raw token" in result.output
    assert not (tmp_path / "b2" / "bundle.json").exists()


def test_speed_check_flags_a_probe_over_its_budget(monkeypatch, capsys):
    import shutil

    from python.av_areas.system.service import speedcheck
    from python.av_cli import cmd_devtools

    monkeypatch.setattr(speedcheck, "run_synthetic_probes", lambda *a: [("slow one", 9.0, 1.0), ("free one", 2.0, None)])
    monkeypatch.setattr(shutil, "which", lambda name: None)
    cmd_devtools._print_synthetic_speed_check()
    out = capsys.readouterr().out
    assert "SLOW" in out and "1 of 2 probes exceeded" in out
