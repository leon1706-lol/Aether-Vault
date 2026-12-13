"""scripts/rss_scoreboard.py scenarios with a fake `av`, plus its docker probes and CLI."""
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location("rss_more", Path(__file__).resolve().parents[1] / "scripts" / "rss_scoreboard.py")
rs = importlib.util.module_from_spec(_spec)
sys.modules["rss_more"] = rs
_spec.loader.exec_module(rs)
sysres = rs.sysres


def run(rc=0, peak=10.0, ms=5.0, out="ok"):
    return sysres.MeasuredRun(rc, ms, peak, out, "", "fake")


@pytest.fixture
def board(monkeypatch):
    b = rs.Scoreboard("av", runs=2, files=3, safetensors_mib=32, commits=2, echo=lambda *a: None)
    b.calls = []

    def fake_run_measured(cmd, **kw):
        b.calls.append(cmd)
        return run()

    monkeypatch.setattr(sysres, "run_measured", fake_run_measured)
    yield b
    b.cleanup()


def test_env_disables_the_daemon(board):
    env = board.env(X="1")
    assert env["AV_NO_DAEMON"] == "1" and env["X"] == "1" and "AV_DAEMON" not in env


def test_run_av_raises_on_failure_unless_unchecked(board, monkeypatch):
    monkeypatch.setattr(sysres, "run_measured", lambda *a, **k: run(rc=3, out="boom"))
    with pytest.raises(RuntimeError, match="failed"):
        board.run_av("status")
    assert board.run_av("status", check=False).returncode == 3


def test_record_with_runs_and_without(board):
    board.record("a", [run(peak=4.0), run(peak=8.0)])
    assert board.rows["a"]["peak_rss_mb"] == 8.0 and board.rows["a"]["avg_peak_rss_mb"] == 6.0
    board.record("b", [run(peak=None)])
    assert board.rows["b"]["peak_rss_mb"] is None
    board.record("c", peak=None)
    assert board.rows["c"]["elapsed_ms"] is None
    board.record("d", peak=3.0, source="x", elapsed_ms=2.0, count=4)
    assert board.rows["d"]["runs"] == 4


def test_setup_and_model_copy(board):
    board.setup(need_model=True)
    assert board.model_src.is_file() and (board.repo / "src").is_dir()
    first = board.fresh_model_copy()
    assert first.is_file() and board.fresh_model_copy().is_file()


def test_simple_scenarios_record_rows(board):
    board.setup(need_model=True)
    board.scenario_status_cold()
    board.scenario_add_small_files()
    board.scenario_add_safetensors()
    board.scenario_add_many_safetensors(count=2, mib_each=32)
    board.scenario_commit()
    board.scenario_log_all()
    assert {"status_cold", "add_small_files", "add_safetensors", "add_many_safetensors", "commit", "log_all"} <= set(board.rows)


def test_pytest_scenario_records_summary(board, monkeypatch):
    monkeypatch.setattr(sysres, "run_measured", lambda *a, **k: run(out="x\n3 passed"))
    board.scenario_pytest("tests/test_x.py", ["-k", "a"])
    assert board.rows["pytest_test_x"]["summary"] == "3 passed"
    monkeypatch.setattr(sysres, "run_measured", lambda *a, **k: run(out=""))
    board.scenario_pytest("tests/test_y.py")
    assert board.rows["pytest_test_y"]["summary"] == ""


class FakeProc:
    pid = 1

    def __init__(self, exited=False, hang=False):
        self.exited, self.hang = exited, hang
        self.killed = False

    def poll(self):
        return 1 if self.exited else None

    def wait(self, timeout=None):
        if self.hang:
            raise subprocess.TimeoutExpired("x", timeout)

    def kill(self):
        self.killed = True


class FakeSampler:
    source = "fake"
    current_mb = 12.0

    def __init__(self, *a, **k):
        pass

    def start(self):
        pass

    def stop(self):
        pass

    def sample(self):
        pass


def _daemon_env(monkeypatch, board, proc, status_out='{"running": true}', trimmed=None):
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: proc)
    monkeypatch.setattr(sysres, "ChildRssSampler", FakeSampler)
    monkeypatch.setattr(rs.time, "sleep", lambda s: None)

    def fake_run(cmd, **kw):
        if "status" in cmd and "--output" in cmd and trimmed is not None and board.trim_phase:
            return subprocess.CompletedProcess(cmd, 0, trimmed, "")
        return subprocess.CompletedProcess(cmd, 0, status_out, "")

    monkeypatch.setattr(subprocess, "run", fake_run)


def test_daemon_scenario_records_all_rows(board, monkeypatch):
    board.trim_phase = True
    board.setup(need_model=True)
    _daemon_env(monkeypatch, board, FakeProc(hang=True), trimmed='{"running": true, "data": {"rss_mb": 7.5}}')
    board.scenario_daemon(rs.DAEMON_SCENARIOS)
    assert board.rows["daemon_idle_trimmed"]["peak_rss_mb"] == 7.5
    assert {"status_daemon_client", "status_daemon", "daemon_after_add"} <= set(board.rows)


def test_daemon_trimmed_falls_back_to_the_sampler(board, monkeypatch):
    board.trim_phase = False
    board.setup(need_model=False)
    _daemon_env(monkeypatch, board, FakeProc(), status_out="not json but "+'"running": true')
    board.scenario_daemon({"daemon_idle_trimmed"})
    assert board.rows["daemon_idle_trimmed"]["source"] == "fake"


def test_daemon_exiting_early_or_never_ready_raises(board, monkeypatch):
    board.trim_phase = False
    _daemon_env(monkeypatch, board, FakeProc(exited=True), status_out="{}")
    with pytest.raises(RuntimeError, match="exited"):
        board.scenario_daemon({"status_daemon"})
    _daemon_env(monkeypatch, board, FakeProc(), status_out="{}")
    with pytest.raises(RuntimeError, match="never reported"):
        board.scenario_daemon({"status_daemon"})


def test_daemon_add_failure_raises(board, monkeypatch):
    board.trim_phase = False
    board.setup(need_model=True)
    _daemon_env(monkeypatch, board, FakeProc())
    monkeypatch.setattr(sysres, "run_measured", lambda cmd, **k: run(rc=1 if "add" in cmd else 0))
    with pytest.raises(RuntimeError, match="daemon add failed"):
        board.scenario_daemon({"daemon_after_add"})


def test_docker_scenario_without_and_with_stats(board, monkeypatch):
    monkeypatch.setattr(rs, "docker_stats", lambda: None)
    board.scenario_docker({"engine_idle"})
    assert board.rows["engine_idle"]["peak_rss_mb"] is None
    monkeypatch.setattr(rs, "docker_stats", lambda: {"aether-vault-engine": 5.0})
    monkeypatch.setattr(rs, "docker_exec_ps", lambda c: {"python": 9.0})
    board.scenario_docker({"engine_idle", "redis_idle", "server_idle", "webui_idle"})
    assert board.rows["engine_idle"]["peak_rss_mb"] == 5.0 and board.rows["redis_idle"]["source"] == "n/a"
    assert board.rows["server_idle"]["peak_rss_mb"] == 9.0 and board.rows["webui_idle"]["source"] == "docker-ps"


def test_parse_mem_usage_units():
    assert rs.parse_mem_usage("2GiB / 8GiB") == 2048.0
    assert rs.parse_mem_usage("512KiB / x") == 0.5
    assert rs.parse_mem_usage("1024B") == 0.0
    assert rs.parse_mem_usage("abcMiB") is None and rs.parse_mem_usage("zzz") is None


def test_docker_stats_paths(monkeypatch):
    monkeypatch.setattr(rs.shutil, "which", lambda n: None)
    assert rs.docker_stats() is None
    monkeypatch.setattr(rs.shutil, "which", lambda n: "/d")

    def boom(*a, **k):
        raise OSError

    monkeypatch.setattr(subprocess, "run", boom)
    assert rs.docker_stats() is None
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 1, "", ""))
    assert rs.docker_stats() is None
    out = "a\t10MiB / 1GiB\nbad line\nb\tnonsense\n"
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, out, ""))
    assert rs.docker_stats() == {"a": 10.0}


def test_docker_exec_ps_groups_by_command(monkeypatch):
    out = "2048 python3.12\n1024 next-server (v1)\n4096 node\n512 nginx\nbroken\nxx py\n"
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, out, ""))
    assert rs.docker_exec_ps("c") == {"python": 2.0, "node": 4.0, "nginx": 0.5}
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 1, "", ""))
    assert rs.docker_exec_ps("c") == {}

    def boom(*a, **k):
        raise subprocess.TimeoutExpired("x", 1)

    monkeypatch.setattr(subprocess, "run", boom)
    assert rs.docker_exec_ps("c") == {}


def test_git_sha_fallback(monkeypatch):
    def boom(*a, **k):
        raise OSError

    monkeypatch.setattr(subprocess, "run", boom)
    assert rs.git_sha() == "unknown"
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, "", ""))
    assert rs.git_sha() == "unknown"


def test_current_child_rss_samples(monkeypatch):
    assert rs._current_child_rss(1, FakeSampler()) == 12.0


def test_main_runs_every_scenario_and_writes_outputs(tmp_path, monkeypatch, capsys):
    called = []
    for name in dir(rs.Scoreboard):
        if name.startswith("scenario_"):
            monkeypatch.setattr(rs.Scoreboard, name, lambda self, *a, _n=name, **k: called.append(_n))
    monkeypatch.setattr(rs.Scoreboard, "setup", lambda self, need_model: called.append(f"setup:{need_model}"))
    out_json, out_md = tmp_path / "o" / "a.json", tmp_path / "a.md"
    rc = rs.main(["--out-json", str(out_json), "--out-md", str(out_md), "--with-docker", "--keep",
                  "--scenarios", ",".join(rs.ALL_SCENARIOS), "--pytest-target", "tests/x.py", "--pytest-extra", "-k a"])
    assert rc == 0 and json.loads(out_json.read_text())["schema"] == rs.SCHEMA and out_md.is_file()
    assert {"scenario_status_cold", "scenario_daemon", "scenario_docker", "scenario_pytest", "setup:True"} <= set(called)
    assert "kept scratch repo" in capsys.readouterr().out


def test_main_rejects_unknown_scenarios(tmp_path):
    with pytest.raises(SystemExit):
        rs.main(["--out-json", str(tmp_path / "a.json"), "--scenarios", "nope"])
