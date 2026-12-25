"""`scripts/driver_bench_fabric.py` with real node processes and tiny objects."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import driver_bench_fabric as fabric  # noqa: E402


def test_the_group_answers_without_the_registry_and_after_a_node_died(tmp_path, monkeypatch, capsys):
    pytest.importorskip("aether_core")
    monkeypatch.setenv("AV_DRIVER_HOME", str(tmp_path / "unused"))  # restored afterwards: the script moves it
    monkeypatch.setattr(fabric, "OBJECT_BYTES", 60_000)
    real = fabric.measure
    monkeypatch.setattr(fabric, "measure", lambda base, count, objects, mbps: real(base, count, objects, mbps, 60_000, 0.5))
    out = tmp_path / "raw.json"
    assert fabric.main(["--nodes", "1,3", "--objects", "4", "--mbps", "500", "--json", str(out)]) == 0
    found = json.loads(out.read_text(encoding="utf-8"))
    assert set(found["1"]) == {"first"} and set(found["3"]) == {"first", "another_node", "one_node_lost"}
    assert found["3"]["another_node"]["from_registry_mb"] == 0 and "| 3 |" in capsys.readouterr().out


def test_a_node_that_does_not_start_is_reported(tmp_path, monkeypatch):
    monkeypatch.setattr(fabric, "SERVE", "print('broken')")
    with pytest.raises(RuntimeError, match="did not start"):
        fabric.listen(tmp_path / "node0")


def test_without_a_json_file_only_the_table_is_printed(monkeypatch, capsys):
    monkeypatch.setattr(fabric, "measure", lambda base, count, objects, mbps: {"first": {"seconds": 1.0, "from_registry_mb": 1.0}})
    assert fabric.main(["--nodes", "1"]) == 0
    assert "| 1 | 1.0 | - | - |" in capsys.readouterr().out
