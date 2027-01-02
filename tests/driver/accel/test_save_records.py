"""`av driver status` says where a save from the card stands."""
from __future__ import annotations

import json
import time

from av_driver import api
from av_driver.accel import control

from av_areas.system.command.driver.group import _status_lines


def records(home):
    return sorted((home / "saves").glob("*.json"))


def test_a_save_is_listed_until_its_program_ended_and_it_was_committed(tmp_path, monkeypatch):
    monkeypatch.setenv("AV_DRIVER_HOME", str(tmp_path))
    assert control.saves() == [] and "saves" not in api.status()
    control.record_save("m.safetensors", "step 1", "writing")
    control.record_save("m.safetensors", "step 1", "committed", "a" * 64)
    control.record_save("m.safetensors", "step 2", "writing")
    control.record_save("m.safetensors", "step 3", "failed", error="disk full")
    assert [r["phase"] for r in sorted(control.saves(), key=lambda r: r["message"])] == ["committed", "writing", "failed"]
    lines = "\n".join(_status_lines(api.status()))
    assert "committed as aaaaaaaaaaaa" in lines and "('step 2'): not committed yet" in lines and "FAILED: disk full" in lines
    monkeypatch.setattr(control, "pid_alive", lambda _pid: False)
    left = {r["message"]: r["phase"] for r in control.saves()}
    assert left == {"step 2": "interrupted", "step 3": "failed"}  # the committed one needs no word any more
    assert "NOT committed" in "\n".join(_status_lines(api.status()))
    assert control.saves(now=time.time() + control.SAVE_KEPT + 5) == [] and records(tmp_path) == []


def test_a_broken_record_and_a_folder_that_cannot_be_written_are_harmless(tmp_path, monkeypatch):
    monkeypatch.setenv("AV_DRIVER_HOME", str(tmp_path))
    (tmp_path / "saves").mkdir()
    (tmp_path / "saves" / "1-x.json").write_text(json.dumps({"pid": "no"}), encoding="utf-8")
    assert control.saves() == [] and records(tmp_path) == []
    (tmp_path / "saves").rmdir()
    (tmp_path / "saves").write_text("a file where the folder belongs", encoding="utf-8")
    control.record_save("m", "x", "writing")
