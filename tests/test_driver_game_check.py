import json
import subprocess

from av_driver.errors import DriverError

from scripts import driver_game_check as check


def smi(text):
    return lambda *a, **kw: subprocess.CompletedProcess(a, 0, stdout=text)


def test_graphics_memory_counts_only_this_process(monkeypatch):
    monkeypatch.setattr(check.subprocess, "run", smi("41, 100\n42, 7\n41, [N/A]\n41, 3\n"))
    assert check.graphics_memory_mb(41) == 103.0

    def missing(*a, **kw):
        raise FileNotFoundError("nvidia-smi")

    monkeypatch.setattr(check.subprocess, "run", missing)
    assert check.graphics_memory_mb(41) is None


def test_a_sample_with_and_without_a_runtime(monkeypatch):
    monkeypatch.setattr(check.quiet, "status", lambda: {"active": True, "reasons": ["a game"]})

    def gone():
        raise DriverError("driver_required", "not running")

    monkeypatch.setattr(check.api, "runtime_info", gone)
    assert check.sample() == {"quiet": True, "reasons": ["a game"], "running": False}
    monkeypatch.setattr(check.api, "runtime_info", lambda: {"pid": 41, "peak_memory_mb": 60.5, "cpu_seconds": 2.0, "mounts": [1, 2]})
    monkeypatch.setattr(check, "graphics_memory_mb", lambda pid: 0.0)
    found = check.sample()
    assert found["running"] and found["memory_mb"] == 60.5 and found["mounts"] == 2 and found["graphics_mb"] == 0.0


def test_the_record_keeps_peaks_and_quiet_time(monkeypatch, tmp_path, capsys):
    answers = iter([{"quiet": False, "reasons": [], "running": True, "memory_mb": 50, "cpu_seconds": 1.0, "graphics_mb": None},
                    {"quiet": True, "reasons": ["game.exe"], "running": True, "memory_mb": 70, "cpu_seconds": 1.5, "graphics_mb": 4.0}])
    monkeypatch.setattr(check, "sample", lambda: next(answers))
    clock = iter([0.0, 1.0, 61.0, 61.0])
    monkeypatch.setattr(check.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(check.time, "sleep", lambda seconds: None)
    target = tmp_path / "record.json"
    assert check.main(["--minutes", "1", "--save", str(target)]) == 0
    summary = json.loads(target.read_text(encoding="utf-8"))["summary"]
    assert summary["peak_memory_mb"] == 70 and summary["peak_graphics_mb"] == 4.0
    assert summary["processor_seconds"] == 0.5 and summary["quiet_samples"] == 1 and summary["quiet_reasons"] == ["game.exe"]
    assert "Saved to" in capsys.readouterr().out


def test_stopping_early_still_saves(monkeypatch, tmp_path):
    def stop():
        raise KeyboardInterrupt

    monkeypatch.setattr(check, "sample", stop)
    target = tmp_path / "record.json"
    assert check.main(["--save", str(target)]) == 0
    summary = json.loads(target.read_text(encoding="utf-8"))["summary"]
    assert summary["samples"] == 0 and summary["peak_memory_mb"] is None and summary["processor_seconds"] is None
