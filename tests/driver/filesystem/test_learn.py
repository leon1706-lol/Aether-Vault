"""Learned loading: remembered per workload, predicted only for the mounted version, off by default and self-switching-off."""
from __future__ import annotations

import json
import subprocess
import sys
import time

import pytest
from click.testing import CliRunner

from av_cli import main
from av_driver import api
from av_driver.fs import learn
from av_driver.fs.adapters import default_adapter
from av_driver.fs.manager import MountManager
from av_sdk.storage import FileEntry, Piece, Snapshot

from .test_history import ADAPTERS, repository  # noqa: F401


def snapshot(*digests: str) -> Snapshot:
    pieces = tuple(Piece(d * 64, i * 10, 10, f"t{i}") for i, d in enumerate(digests))
    entry = FileEntry("m.safetensors", 10 * len(pieces), "h", "blob", "layered", pieces)
    return Snapshot("c", "main", 0.0, {entry.path: entry})


def test_nothing_happens_until_it_is_switched_on():
    learn.record("w", ["a"], [])
    assert learn.plan("w", snapshot("a"), 1000) == ([], {}) and learn.status()["workloads"] == 0


def test_two_runs_predict_the_same_parts_of_a_newer_version():
    learn.set_on(True)
    old = snapshot("a", "b", "c")
    trace = learn.Trace()
    trace.note(old.files["m.safetensors"], 2)
    trace.note(old.files["m.safetensors"], 0)
    trace.note(old.files["m.safetensors"], 2)
    for _ in range(2):
        learn.record("w", trace.parts(), [])
    predicted, ahead = learn.plan("w", snapshot("a", "b", "d"), 1000)  # tensor t2 changed: the new digest is fetched
    assert predicted == ["m.safetensors|t2", "m.safetensors|t0"] and ahead == {"d" * 64: 10, "a" * 64: 10}
    assert learn.plan("w", snapshot("a"), 1000)[0] == ["m.safetensors|t0"]
    assert learn.plan("other", old, 1000) == ([], {})
    assert learn.status() == {"on": True, "off_reason": None, "workloads": 1, "parts": 4}


def test_only_the_last_five_runs_count_and_useless_predictions_switch_it_off():
    learn.set_on(True)
    for n in range(7):
        learn.record("w", [f"k{n}"], [])
    assert learn.load()["workloads"]["w"] == [["k2"], ["k3"], ["k4"], ["k5"], ["k6"]]
    learn.record("w", ["x"], [f"p{n}" for n in range(9)])
    assert learn.status()["on"]  # nine predictions are too few to judge
    learn.record("w", ["p0"], [f"p{n}" for n in range(10)])
    state = learn.status()
    assert not state["on"] and "only 1 of 10" in state["off_reason"]
    assert learn.set_on(True)["off_reason"] is None and learn.clear()["parts"] == 0


def test_the_command_switches_it(tmp_path):
    runner = CliRunner()
    assert "off" in runner.invoke(main.cli, ["driver", "learn"]).output
    assert "on" in runner.invoke(main.cli, ["driver", "learn", "on"]).output
    out = json.loads(runner.invoke(main.cli, ["--output", "json", "driver", "learn", "clear"]).output)
    assert out["data"]["on"] is True and out["data"]["parts"] == 0
    learn.record("w", ["a"], [f"p{n}" for n in range(20)])
    assert "switched itself off" in runner.invoke(main.cli, ["driver", "learn", "status"]).output


@pytest.mark.skipif(not ADAPTERS, reason="needs a filesystem driver")
def test_a_third_mount_has_the_bytes_before_anyone_reads(repository, tmp_path):  # noqa: F811
    root, _ = repository
    learn.set_on(True)
    point = tmp_path / "point"
    point.mkdir()
    spec = {"path": str(point), "repo": {"kind": "local", "root": str(root)}, "name": "l", "workload": "train"}
    manager = MountManager(default_adapter(ADAPTERS[0]), wait=30)
    for _run in range(2):
        manager.mount(spec)
        code = "import sys; open(sys.argv[1], 'rb').read()"
        subprocess.run([sys.executable, "-c", code, str(point / "sub" / "note.txt")], check=True, timeout=60)
        manager.unmount("l")
    api.cache_clear()
    record = manager.mount(spec)
    try:
        mounted = manager._find(record["id"])
        assert mounted.predicted == ["sub/note.txt|#0"]
        digest = mounted.host.snapshot.files["sub/note.txt"].pieces[0].digest
        end = time.time() + 30
        while not mounted.cache.may_read(mounted.host.service.scope, digest) and time.time() < end:
            time.sleep(0.02)
        assert mounted.cache.may_read(mounted.host.service.scope, digest)
    finally:
        manager.unmount_all()


def test_a_crash_while_remembering_keeps_what_was_known(monkeypatch):
    from av_driver.core import files

    learn.set_on(True)
    learn.record("w", ["a"], [])

    def killed(*_a):
        raise KeyboardInterrupt

    monkeypatch.setattr(files.os, "replace", killed)
    try:
        learn.record("w", ["b"], [])
    except KeyboardInterrupt:
        pass
    assert learn.load()["workloads"]["w"] == [["a"]] and not list(learn.path().parent.glob("*.tmp"))
