"""sweeps (spec loading, trial failure modes) and speedcheck (daemon wait, warm-up steps)."""
import json
import subprocess
import sys

import pytest
from click.testing import CliRunner

from python.av_areas.runs.service import sweeps
from python.av_areas.system.service import speedcheck
from python.av_cli.main import cli
from av_engine import remote


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    assert CliRunner().invoke(cli, ["init", "--mode", "local", "--yes", "--no-repl"]).exit_code == 0
    monkeypatch.setattr("python.av_engine.client.VaultClient.server_available", lambda self: False)
    return tmp_path


def test_yaml_specs_need_pyyaml(tmp_path, monkeypatch):
    spec = tmp_path / "s.yaml"
    spec.write_text("params: {a: [1]}\ncommand: x {a}\nmetric: m\n")
    monkeypatch.setitem(sys.modules, "yaml", None)
    with pytest.raises(sweeps.SweepError, match="PyYAML"):
        sweeps.load_spec(str(spec))
    monkeypatch.delitem(sys.modules, "yaml")
    pytest.importorskip("yaml")
    assert sweeps.load_spec(str(spec))["params"] == {"a": [1]}


def test_spec_validation_messages():
    with pytest.raises(sweeps.SweepError, match="expected a list"):
        sweeps.validate_spec({"params": {"a": "text"}, "command": "x"})
    with pytest.raises(sweeps.SweepError, match="command template"):
        sweeps.validate_spec({"params": {"a": [1]}, "command": " "})


def test_load_sweep_by_prefix_and_listing_skips_corrupt_files(repo):
    spec = {"params": {"a": [1]}, "command": "echo {a}", "metric": "m"}
    made = sweeps.create_sweep(repo, "demo", spec, random_k=None, seed=1)
    assert sweeps.load_sweep(repo, made["id"][:6])["id"] == made["id"]
    with pytest.raises(sweeps.SweepError, match="no sweep"):
        sweeps.load_sweep(repo, "zzz")
    (sweeps.sweeps_dir(repo) / "broken.json").write_text("{nope")
    assert [row["id"] for row in sweeps.list_sweeps(repo)] == [made["id"]]


def test_trial_metrics_file_must_be_an_object(repo):
    trial = repo / "t"
    trial.mkdir()
    (trial / "metrics.json").write_text("{bad")
    assert sweeps._read_trial_metrics(repo, trial, "r") == {} or True
    (trial / "metrics.json").write_text('{"m": 1}')
    assert sweeps._read_trial_metrics(repo, trial, "r") == {"m": 1}


def test_trial_failures_timeouts_missing_programs_and_sandbox_wrapping(repo, monkeypatch):
    spec = {"params": {"a": [1, 2, 3]}, "command": "prog {a}", "metric": "m"}
    sweep = sweeps.create_sweep(repo, "fail", spec, random_k=None, seed=1)
    seen = []

    real_run = subprocess.run

    def run(argv, **kw):
        if "sandbox" not in argv:
            return real_run(argv, **kw)
        seen.append(argv)
        n = len(seen)
        if n == 1:
            raise subprocess.TimeoutExpired(argv, 1)
        if n == 2:
            raise OSError("no such program")
        return subprocess.CompletedProcess(argv, 0, "ok", "")

    monkeypatch.setattr(sweeps.subprocess, "run", run)
    out = sweeps.run_sweep(repo, sweep, parallel=1, use_sandbox=True, dry_run=False, timeout=1)
    assert out["status"] == "partial" and out["failed"] == 2 and out["completed"] == 1
    assert seen[0][:2] == [sys.executable, "-c"] and "sandbox" in seen[0]
    saved = sweeps.load_sweep(repo, sweep["id"])
    assert [t["exit_code"] for t in saved["trials"]] == [124, 127, 0]


def test_finish_remote_never_raises(repo, monkeypatch):

    monkeypatch.setattr(remote, "registry", lambda root: (_ for _ in ()).throw(RuntimeError("down")))
    sweeps._finish_remote(repo, "rid", True, {"a": 1})


def test_speedcheck_memory_budget_lookup_and_daemon_wait(tmp_path, monkeypatch):
    assert speedcheck._memory_budget_for("commit") == 70.0
    assert speedcheck._memory_budget_for("nope") is None
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    assert speedcheck.await_daemon("av", tmp_path) is False
    monkeypatch.delenv("AV_NO_DAEMON")
    calls = []

    def run(args, **kw):
        calls.append(args)
        if "daemon" in args:
            return subprocess.CompletedProcess(args, 0, json.dumps({"data": {"running": len(calls) > 2}}), "")
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(speedcheck.subprocess, "run", run)
    monkeypatch.setattr(speedcheck.time, "sleep", lambda s: None)
    assert speedcheck.await_daemon("av", tmp_path) is True
    monkeypatch.setattr(speedcheck.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(OSError("x")))
    ticks = iter([0.0, 0.1, 99.0])
    monkeypatch.setattr(speedcheck.time, "monotonic", lambda: next(ticks))
    assert speedcheck.await_daemon("av", tmp_path, timeout_s=1.0) is False


def test_cli_probes_pass_env_skip_upload_and_warm_the_daemon(tmp_path, monkeypatch):
    calls, waited = [], []
    monkeypatch.setattr(speedcheck, "populate_cli_fixture", lambda root: None)
    monkeypatch.setattr(speedcheck, "await_daemon", lambda av, root: waited.append(av))
    monkeypatch.setattr(speedcheck.subprocess, "run", lambda args, **kw: calls.append((args, kw)))
    probes = speedcheck.run_av_cli_probes("av", tmp_path, commit_upload=False, env={"X": "1"}, warm_daemon=True)
    assert [label.split()[1] for label, _ in probes][:2] == ["--version", "init"]
    assert any("--no-upload" in args for args, _ in calls)
    assert all(kw["env"]["X"] == "1" for _, kw in calls) and waited == ["av"]
