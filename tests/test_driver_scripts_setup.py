"""The soak and watchdog scripts build their scratch repository with the benchmark's workloads: a changed field there
must not break them unnoticed."""
from __future__ import annotations

import random
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import driver_soak  # noqa: E402
import watchdog_drill  # noqa: E402


def test_the_soak_prepares_its_repository(tmp_path, monkeypatch):
    pytest.importorskip("aether_core")
    monkeypatch.setenv("AV_DRIVER_HOME", str(tmp_path / "home"))
    soak = driver_soak.Soak(tmp_path, random.Random(1).randrange(1 << 31))
    soak.prepare()
    assert soak.files and all(soak.files.values())


def test_the_watchdog_drill_asks_for_a_repository_the_workloads_can_build(tmp_path, monkeypatch):
    from av_driver.bench import workloads

    class Built(Exception):
        pass

    def built(repo, size):
        raise Built(size.small_files, size.members)

    monkeypatch.setattr(workloads, "make_repository", built)
    with pytest.raises(Built) as asked:
        watchdog_drill.drill(tmp_path, 1, 1)
    assert asked.value.args == (40, 0)
