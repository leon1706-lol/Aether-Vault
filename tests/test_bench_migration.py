"""The migration cases of the regression gate: the source they make and what they report."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import bench_gate  # noqa: E402
import bench_migration as bench  # noqa: E402


def test_the_source_is_a_git_history_with_one_change_per_commit(tmp_path):
    bench.make_source(tmp_path / "s", 3)
    log = subprocess.run(["git", "-C", str(tmp_path / "s"), "log", "--oneline"], capture_output=True, text=True).stdout
    assert len(log.splitlines()) == 3 and bench.history(3) == bench.history(3)


def test_an_av_without_migrate_reports_nothing_and_the_gate_passes(tmp_path, monkeypatch):
    monkeypatch.setattr(bench.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 2))
    out = tmp_path / "m.json"
    assert bench.main(["--av", "old", "--out", str(out)]) == 0 and json.loads(out.read_text()) == {}
    assert bench_gate.main([str(out)] * 4) == 0


def test_the_older_migrate_group_is_not_taken_for_migration(tmp_path, monkeypatch):
    def run(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 2 if "sources" in cmd else 0)

    monkeypatch.setattr(bench.subprocess, "run", run)
    out = tmp_path / "m.json"
    assert bench.main(["--av", "av-1.15", "--out", str(out)]) == 0 and json.loads(out.read_text()) == {}


def test_what_is_measured(tmp_path, monkeypatch):
    seconds = {"full": 10.0, "none": 6.0}

    def timed(av, source, into, verify):
        (into / ".av" / "objects").mkdir(parents=True)
        (into / ".av" / "objects" / "o").write_bytes(b"x" * 4096)
        return seconds[verify]

    monkeypatch.setattr(bench, "timed", timed)
    monkeypatch.setattr(bench, "peak_mb", lambda: 120.0)
    monkeypatch.setattr(bench, "make_source", lambda folder, commits: None)
    found = bench.measure("av", 2, tmp_path)
    assert found["run_seconds"] == 10.0 and found["checking_share"] == 0.4 and found["peak_mb"] == 120.0
    assert 0.3 < found["stored_per_source_byte"] <= 1.0


def test_a_real_run(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(bench.subprocess, "run", lambda cmd, **k: calls.append(cmd) or subprocess.CompletedProcess(cmd, 0))
    assert bench.timed("av", tmp_path, tmp_path / "i", "none") >= 0 and calls[0][:2] == ["av", "migrate"]
    assert bench.peak_mb() is None or bench.peak_mb() >= 0


def test_the_folder_case_beside_git(tmp_path, monkeypatch):
    def timed(av, source, into, verify):
        (into / ".av" / "objects").mkdir(parents=True)
        (into / ".av" / "objects" / "o").write_bytes(b"x" * 4096)
        return {"full": 8.0, "none": 6.0}[verify]

    monkeypatch.setattr(bench, "timed", timed)
    found = bench.measure_folder("av", 3, tmp_path)
    assert found["run_seconds"] == 8.0 and found["checking_share"] == 0.25 and 0 < found["stored_per_source_byte"] < 1
    assert len(list((tmp_path / "source").rglob("*.bin"))) == 3


def test_both_cases_are_written(tmp_path, monkeypatch):
    monkeypatch.setattr(bench.subprocess, "run", lambda cmd, **k: subprocess.CompletedProcess(cmd, 0))
    monkeypatch.setattr(bench, "measure", lambda *a: {"run_seconds": 1.0})
    monkeypatch.setattr(bench, "measure_folder", lambda *a: {"run_seconds": 2.0})
    out = tmp_path / "m.json"
    assert bench.main(["--out", str(out)]) == 0 and sorted(json.loads(out.read_text())) == ["migration", "migration_folder"]
