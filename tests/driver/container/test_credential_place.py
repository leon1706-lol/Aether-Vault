"""The helper's credential file lies in memory where the system has a place for that."""
from __future__ import annotations

from av_driver.container.runtime import Containers


def test_the_runtime_folder_is_used_when_there_is_one(tmp_path, monkeypatch):
    monkeypatch.setenv("AV_DRIVER_HOME", str(tmp_path / "home"))
    containers = Containers.__new__(Containers)
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    assert containers._run_folder("job1") == tmp_path / "home" / "containers" / "job1" / "run"
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "memory"))
    assert containers._run_folder("job1") == tmp_path / "memory" / "aether-vault" / "containers" / "job1"
