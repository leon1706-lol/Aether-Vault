"""`av driver benchmark` with a tiny data set; the mount is stood in by the folder itself, so no filesystem driver is needed."""
from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner

from av_cli.main import cli
import pytest
from av_driver import api
from av_driver.bench import report, run
from av_driver.bench import workloads as w
from av_driver.errors import DriverError

TINY = w.Size(small_files=5, large_mb=1, tensors=2, tensor_mb=1, random_reads=3)


class FakeFs:
    def __init__(self) -> None:
        self.folder, self.calls = "", []

    def mount(self, mount):
        self.calls.append("mount")
        self.folder = mount.repo
        return mount.repo

    def unmount(self, path):
        self.calls.append("unmount")


def test_every_way_is_timed_and_reported(tmp_path, monkeypatch):
    fs = FakeFs()
    monkeypatch.setattr(run.Driver, "open", classmethod(lambda cls: type("D", (), {"fs": fs})()))
    for name in ("enable", "stop", "cache_clear"):
        monkeypatch.setattr(api, name, lambda *a, _name=name: fs.calls.append(_name))
    monkeypatch.setenv("AV_DRIVER_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(api, "runtime_info", lambda: {"cpu_seconds": 0.5, "peak_memory_mb": 40.0})
    counted = "".join(f"av_driver_{name} {value}\n" for name, value in zip(run.COUNTED, (2e9, 1e6, 3, 1)))
    monkeypatch.setattr(api, "metrics", lambda: {"text": "# HELP x\n" + counted})
    said: list[str] = []
    result = run.measure(tmp_path, TINY, 2, True, said.append)
    assert result["runtime"]["cache_hit_rate"] == 0.75 and result["runtime"]["cpu_s_per_gb"] == 0.25
    assert set(result["throughput_mb_s"]["large"]) == set(run.WAYS) and result["mount_ms"]["median"] >= 0
    assert set(result["files_per_s"]) == {"1", "4", "16"} and "run 2 of 2" in said
    assert "cache_clear" in fs.calls and fs.calls[-2] == "unmount"
    table = report.markdown(result)
    assert "Mount, warm cache" in table and "Random 4 KiB read" in table and "not measured" not in table
    assert report.over_budget(result, {"mount_ms": 1e9, "mount_warm_share_of_local": 0.0, "idle_status_ms": 1e9}) == []
    assert len(report.over_budget(result, {"mount_ms": -1, "mount_cold_share_of_local": 1e9, "unknown": 1})) == 2


def test_a_runtime_that_is_gone_is_not_counted(tmp_path, monkeypatch):
    def gone():
        raise DriverError("validation", "the AV Driver runtime is not running")

    monkeypatch.setattr(run.Driver, "open", classmethod(lambda cls: None))
    monkeypatch.setattr(api, "runtime_info", gone)
    mounting = run.Mounting(tmp_path)
    mounting.path = str(tmp_path)
    mounting.sample()
    assert mounting.used == [] and run.usage(mounting.used) is None


def test_without_a_filesystem_driver_the_mount_rows_say_so(tmp_path):
    result = run.measure(tmp_path, TINY, 1, False)
    assert result["mount_ms"] is None and "mount_warm" not in result["throughput_mb_s"]["large"]
    assert "not measured" in report.markdown(result)
    assert report.over_budget(result, {"mount_ms": 1, "mount_warm_share_of_local": 1}) == []


def test_the_command_writes_both_files_and_checks_budgets(tmp_path, monkeypatch):
    result = run.measure(tmp_path / "data", TINY, 1, False)
    monkeypatch.setattr(run, "benchmark", lambda quick, runs, say: result)
    out, table, budgets = tmp_path / "raw.json", tmp_path / "table.md", tmp_path / "budgets.json"
    done = CliRunner().invoke(cli, ["driver", "benchmark", "--quick", "--save-json", str(out), "--markdown", str(table)])
    assert done.exit_code == 0, done.output
    assert json.loads(out.read_text(encoding="utf-8"))["runs"] == 1 and table.read_text(encoding="utf-8").startswith("## Five ways")
    budgets.write_text(json.dumps({"budgets": {"idle_status_ms": 0}}))
    done = CliRunner().invoke(cli, ["--output", "json", "driver", "benchmark", "--budgets", str(budgets)])
    assert done.exit_code == 15 and "over budget" in done.output


def test_the_scratch_folder_is_the_drivers_home_and_goes_away(monkeypatch, tmp_path):
    for before in (None, str(tmp_path)):
        if before is None:
            monkeypatch.delenv("AV_DRIVER_HOME", raising=False)
        else:
            monkeypatch.setenv("AV_DRIVER_HOME", before)
        with w.scratch() as base:
            assert Path(__import__("os").environ["AV_DRIVER_HOME"]).parent == base
        assert not base.exists() and __import__("os").environ.get("AV_DRIVER_HOME") == before


def test_a_folder_still_in_use_is_tried_again(tmp_path, monkeypatch):
    folder = tmp_path / "scratch"
    folder.mkdir()
    real, left = w.shutil.rmtree, [2]

    def busy(path, ignore_errors):
        if left[0]:
            left[0] -= 1
        else:
            real(path, ignore_errors=ignore_errors)

    monkeypatch.setattr(w.shutil, "rmtree", busy)
    monkeypatch.setattr(w.time, "sleep", lambda _s: None)
    w.remove(folder)
    assert not folder.exists()
    folder.mkdir()
    left[0] = 99
    w.remove(folder, tries=3)
    assert folder.exists()


def test_nothing_is_sampled_without_a_mount(tmp_path, monkeypatch):
    monkeypatch.setattr(run.Driver, "open", classmethod(lambda cls: None))
    monkeypatch.setattr(api, "runtime_info", lambda: pytest.fail("asked a runtime although nothing is mounted"))
    mounting = run.Mounting(tmp_path)
    mounting.sample()
    assert mounting.used == []
