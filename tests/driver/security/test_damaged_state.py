"""Hand-damaged local state is refused with a Driver error, never obeyed and never destroyed (found by fuzzing)."""
from __future__ import annotations

import json

import pytest

from av_driver import jobs
from av_driver.errors import DriverError
from av_driver.fs.overlay import Overlay
from av_driver.security import access
from av_sdk import storage

SNAPSHOT = storage.Snapshot("0" * 64, "main", 0.0, {})
JOB = {"version": 1, "schema": "driver-job-1.0", "job": "0" * 16, "repo": ".", "commit": "a" * 64, "files": [],
       "expires": 2000000000, "digest": "c"}


@pytest.mark.parametrize("journal", [b"5\n", b'{"k": 0}\n', b'{"k": 0, "a": {}}\n{"k": 1}\n', b"\x80",
                                     b'junk\n{"k": 1}\n'])
def test_a_damaged_journal_is_refused_and_nothing_is_removed(tmp_path, journal):
    (tmp_path / "files").mkdir()
    (tmp_path / "files" / "7").write_bytes(b"unsaved work")
    (tmp_path / "journal.log").write_bytes(journal)
    with pytest.raises(DriverError) as raised:
        Overlay(SNAPSHOT, None, tmp_path)
    assert raised.value.code == "integrity_failed"
    assert (tmp_path / "journal.log").read_bytes() == journal
    assert (tmp_path / "files" / "7").read_bytes() == b"unsaved work"


@pytest.mark.parametrize("change", [{"job": "../../outside"}, {"job": 5}, {"files": [1]}, {"expires": "soon"}])
def test_a_job_file_cannot_name_a_record_outside_the_job_folder(tmp_path, change):
    (tmp_path / "job.json").write_text(json.dumps({**JOB, **change}), encoding="utf-8")
    with pytest.raises(DriverError) as raised:
        jobs.load(tmp_path / "job.json")
    assert raised.value.code == "validation"


@pytest.mark.parametrize("stored", [{"version": 1}, {"version": 1, "agents": [], "rules": []},
                                    {"version": 1, "agents": {"a": {}}, "rules": []},
                                    {"version": 1, "agents": {}, "rules": [{"agent": "a"}]}])
def test_damaged_access_rules_allow_nothing(tmp_path, monkeypatch, stored):
    monkeypatch.setenv("AV_DRIVER_HOME", str(tmp_path))
    access.path().parent.mkdir(parents=True, exist_ok=True)
    access.path().write_text(json.dumps(stored), encoding="utf-8")
    with pytest.raises(DriverError):
        access.allowed("a", ["m"], 1)
