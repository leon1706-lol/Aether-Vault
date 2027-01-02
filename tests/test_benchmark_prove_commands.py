"""`av benchmark` option handling/report paths and `av prove` (lake faked)."""
import json
import sys
from pathlib import Path
import types

import pytest
from click.testing import CliRunner

from benchmarks.tool_runner import BenchmarkResult, Row, ToolStatus
from python.av_areas.system.service import formal
from python.av_cli import cmd_devtools, main as main_mod
from python.av_cli.main import cli


def av(*args):
    return CliRunner().invoke(cli, list(args))


def result_for(name, av_value=10.0, lfs_value=20.0):
    return BenchmarkResult(
        name=name, title="T", description="d", tool_order=["av", "git-lfs"],
        rows=[Row(operation="re-add unchanged", values={"av": av_value, "git-lfs": lfs_value},
                  statuses={"av": ToolStatus.AVAILABLE, "git-lfs": ToolStatus.AVAILABLE})])


@pytest.fixture
def bench(tmp_path, monkeypatch):
    (tmp_path / "benchmarks").mkdir()
    monkeypatch.setattr(main_mod, "_find_source_root", lambda: tmp_path)
    monkeypatch.delenv("AV_NO_DAEMON", raising=False)
    calls = []
    state = {"value": 10.0}

    def run(tool_order, repeat=3):
        calls.append((tool_order, repeat))
        return result_for("noop_status_speed", state["value"])

    fake = types.SimpleNamespace(run=run)
    real_import = cmd_devtools.importlib.import_module
    monkeypatch.setattr(cmd_devtools.importlib, "import_module",
                        lambda name, *a: fake if name.startswith("benchmarks.bench_") else real_import(name, *a))
    monkeypatch.setattr(cmd_devtools, "_sync_readme_benchmark_table", lambda results: calls.append("readme"))
    monkeypatch.setattr(cmd_devtools, "_sync_benchmark_displays", lambda results: calls.append("displays"))
    return tmp_path, calls, state


def test_benchmark_rejects_bad_input(bench, tmp_path_factory, monkeypatch):
    root, calls, state = bench
    assert "Unknown benchmark name(s): nope" in av("benchmark", "--only", "nope").output
    assert av("benchmark", "--vs", "svn").exit_code == 1
    assert CliRunner().invoke(cli, ["--output", "json", "benchmark", "--only", "nope"]).exit_code == 15
    assert CliRunner().invoke(cli, ["--output", "json", "benchmark", "--vs", "svn"]).exit_code == 15
    empty = tmp_path_factory.mktemp("nobench")
    monkeypatch.setattr(main_mod, "_find_source_root", lambda: empty)
    assert "requires a development install" in av("benchmark").output
    assert CliRunner().invoke(cli, ["--output", "json", "benchmark"]).exit_code == 15


def test_benchmark_report_snapshot_and_baseline(bench, monkeypatch):
    root, calls, state = bench
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    warned = av("benchmark", "--only", "noop_status_speed", "--vs", "git-lfs", "--repeat", "1")
    assert "AV_NO_DAEMON is set in this shell" in warned.output and warned.exit_code == 0
    monkeypatch.delenv("AV_NO_DAEMON")
    report, snapshot = root / "bench.md", root / "snap.json"
    full = av("benchmark", "--markdown", str(report), "--save-json", str(snapshot), "--repeat", "1")
    assert full.exit_code == 0 and f"Wrote {report}" in full.output and "Saved benchmark snapshot" in full.output
    assert "readme" in calls and "displays" in calls and report.read_text(encoding="utf-8")
    calls.clear()
    av("benchmark", "--only", "noop_status_speed", "--markdown", str(report), "--no-daemon", "--repeat", "1")
    assert "readme" not in calls
    state["value"] = 40.0
    regressed = av("benchmark", "--only", "noop_status_speed", "--baseline", str(snapshot), "--repeat", "1")
    assert regressed.exit_code == 1
    envelope = CliRunner().invoke(cli, ["--output", "json", "benchmark", "--only", "noop_status_speed", "--baseline", str(snapshot), "--save-json", str(snapshot) + ".2"])
    assert envelope.exit_code == 1 and json.loads(envelope.output)["data"]["regressed"] is True
    state["value"] = 10.0
    ok = CliRunner().invoke(cli, ["--output", "json", "benchmark", "--only", "noop_status_speed", "--markdown", str(report)])
    assert ok.exit_code == 0 and json.loads(ok.output)["data"]["markdown_path"] == str(report)


def test_benchmark_old_run_signature_and_dump(bench, monkeypatch, tmp_path):
    root, calls, state = bench

    def old_run(tool_order):
        calls.append(("old", tool_order))
        return result_for("noop_status_speed")

    monkeypatch.setattr(cmd_devtools.importlib, "import_module", lambda name, *a: types.SimpleNamespace(run=old_run))
    dump = tmp_path / "dump.json"
    out = av("benchmark", "--only", "noop_status_speed", "--dump-results", str(dump))
    assert out.exit_code == 0 and ("old", ["av", "git-lfs", "dvc", "mlflow"]) in calls
    assert json.loads(dump.read_text())


def test_benchmark_lowmem_delegates(bench, monkeypatch):
    root, calls, state = bench
    seen = []

    def fake_sub(name, tool_order, repeat, no_daemon, min_free, json_mode, parser):
        seen.append((name, min_free))
        return result_for(name)

    monkeypatch.setattr(cmd_devtools, "_run_benchmark_in_subprocess", fake_sub)
    assert av("benchmark", "--only", "noop_status_speed", "--lowmem", "--min-free-mb", "123").exit_code == 0
    assert seen == [("noop_status_speed", 123)]


# ---- av prove ---------------------------------------------------------------------

@pytest.fixture
def lean(tmp_path, monkeypatch):
    specs = tmp_path / "formal" / "AetherVaultFormal"
    specs.mkdir(parents=True)
    (specs / "Merge.lean").write_text("theorem ok : True := trivial\n")
    (specs / "Hash.lean").write_text("theorem bad : False := by\n  sorry\n")
    monkeypatch.setattr(formal, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(formal, "cases_dir", lambda: tmp_path / "cases")
    return tmp_path


def test_prove_list_and_sorry_scan(lean):
    assert av("prove", "--list").output.split() == ["Hash", "Merge"]
    scan = av("prove", "--check-sorry")
    assert scan.exit_code == 1 and "unfinished proof: formal/AetherVaultFormal/Hash.lean:2" in scan.output and "1 sorry/admit" in scan.output
    (lean / "formal" / "AetherVaultFormal" / "Hash.lean").write_text("theorem fine : True := trivial\n")
    assert av("prove", "--check-sorry").exit_code == 0


def test_prove_build_and_regen_cases(lean, monkeypatch):
    monkeypatch.setattr(formal, "lake_command", lambda: None)
    missing = av("prove")
    assert missing.exit_code == 2 and "lake not found" in missing.output
    monkeypatch.setattr(formal, "lake_command", lambda: "lake")
    monkeypatch.setattr(formal, "lake_env", lambda: {})
    runs = []
    codes = {"build": 0, "gen": 0}

    def run(cmd, **kw):
        runs.append(cmd)
        if cmd[1] == "build":
            return types.SimpleNamespace(returncode=codes["build"])
        if not codes["gen"]:
            (Path(cmd[-1]) / "merge.json").write_text(json.dumps({"spec_files": ["AetherVaultFormal/Merge.lean"]}))
        return types.SimpleNamespace(returncode=codes["gen"])

    monkeypatch.setattr(cmd_devtools.subprocess, "run", run) if False else None
    import subprocess

    monkeypatch.setattr(subprocess, "run", run)
    assert av("prove", "--module", "Merge").exit_code == 0 and runs[-1] == ["lake", "build", "AetherVaultFormal.Merge"]
    codes["build"] = 3
    assert av("prove", "--regen-cases").exit_code == 3
    codes["build"] = 0
    codes["gen"] = 4
    assert av("prove", "--regen-cases").exit_code == 4
    codes["gen"] = 0
    done = av("prove", "--regen-cases")
    assert done.exit_code == 0 and "regenerated 1 case files" in done.output
    stamped = json.loads((lean / "cases" / "merge.json").read_text())
    assert len(stamped["spec_sha256"]) == 64
    written = (lean / "cases" / "merge.json").stat().st_mtime_ns
    assert av("prove", "--regen-cases").exit_code == 0  # nothing changed, so nothing is rewritten
    assert (lean / "cases" / "merge.json").stat().st_mtime_ns == written
    assert sys
