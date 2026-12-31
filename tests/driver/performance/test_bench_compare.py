"""The base-against-candidate check of the benchmark."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location("driver_bench_compare", ROOT / "scripts" / "driver_bench_compare.py")
assert spec is not None and spec.loader is not None
compare = importlib.util.module_from_spec(spec)
spec.loader.exec_module(compare)


def result(mount: float, warm: float) -> dict:
    return {"mount_ms": {"median": mount}, "throughput_mb_s": {"large": {"mount_warm": {"median": warm}}}}


def test_only_a_clear_loss_fails(tmp_path, capsys):
    base, near, slow = result(100, 1000), result(120, 800), result(100, 500)
    assert compare.compare(base, near, 0.3)[1] == []
    assert compare.compare(base, slow, 0.3)[1] == ["warm mount, one large file"]
    assert compare.compare(base, result(200, 2000), 0.3)[1] == ["mount time"]
    for name, made in (("base", base), ("slow", slow), ("empty", {"mount_ms": None})):
        (tmp_path / f"{name}.json").write_text(json.dumps(made), encoding="utf-8")
    assert compare.main([str(tmp_path / "base.json"), str(tmp_path / "base.json")]) == 0
    assert compare.main([str(tmp_path / "base.json"), str(tmp_path / "slow.json")]) == 1
    assert compare.main([str(tmp_path / "empty.json"), str(tmp_path / "slow.json")]) == 0
    assert "not measured" in capsys.readouterr().out


def test_processor_time_and_memory_are_held_to_15_percent():
    base = {"runtime": {"cpu_s_per_gb": 4.0, "peak_memory_mb": 100.0}}
    within = {"runtime": {"cpu_s_per_gb": 4.5, "peak_memory_mb": 114.0}}
    beyond = {"runtime": {"cpu_s_per_gb": 4.7, "peak_memory_mb": 116.0}}
    assert compare.compare(base, within, 0.3)[1] == []
    assert compare.compare(base, beyond, 0.3)[1] == ["processor time per GB served", "peak memory of the Driver"]
    assert compare.compare(base, beyond, 0.05)[1] == ["processor time per GB served", "peak memory of the Driver"]


def test_one_noisy_round_does_not_decide(tmp_path):
    for name, made in (("base", result(100, 1000)), ("noisy", result(160, 1000)), ("fine", result(101, 1000))):
        (tmp_path / f"{name}.json").write_text(json.dumps(made), encoding="utf-8")
    base, noisy, fine = (str(tmp_path / f"{name}.json") for name in ("base", "noisy", "fine"))
    assert compare.main([base, noisy]) == 1
    assert compare.main([base, noisy, "--also", base, fine, "--also", base, fine]) == 0
    assert compare.main([base, noisy, "--also", base, noisy, "--also", base, fine]) == 1  # a loss that stays is a loss
