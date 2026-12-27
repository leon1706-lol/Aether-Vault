"""`av fs mount --source`, `refresh` and `adopt` as typed."""
from __future__ import annotations

import json

import pytest
from click.testing import CliRunner

from av_cli.main import cli
from av_driver.fs.adapters import default_adapter
from av_driver import api
from av_driver.core import state as state_mod


def av(*args, code: int = 0):
    result = CliRunner().invoke(cli, ["--output", "json", *args])
    assert result.exit_code == code, result.output
    return json.loads(result.output)


def test_options_that_do_not_go_together(tmp_path):
    for args in (["--source", "x", "--repo", "."], ["--repo", ".", "--allow-private"], ["--source", "x", "--ref", "main"]):
        answer = av("fs", "mount", str(tmp_path / "m"), *args, code=15)
        assert answer["error"]["code"] == "validation", args


@pytest.mark.skipif(default_adapter(None) is None, reason="needs a filesystem driver")
def test_mount_refresh_and_adopt(tmp_path_factory, monkeypatch):
    if not any(api.filesystem_drivers().values()):
        pytest.skip("no filesystem driver on this computer")
    data = tmp_path_factory.mktemp("data")
    (data / "one.txt").write_text("1")
    repo, point = tmp_path_factory.mktemp("repo"), tmp_path_factory.mktemp("point")
    monkeypatch.chdir(repo)
    av("init", "--mode", "local", "--yes", "--no-repl")
    state_mod.enable(["fs", "cache", "lake", "writeback"])
    try:
        mounted = av("fs", "mount", str(point), "--source", str(data), "--name", "d")["data"]
        assert mounted["ref"] == "source data, not versioned"
        (data / "two.txt").write_text("2")
        assert av("fs", "refresh", "d")["ok"] and (point / "two.txt").read_text() == "2"
        adopted = av("fs", "adopt", "d", "--into", str(repo), "-m", "taken over")["data"]
        assert adopted["files"] == 2
        av("fs", "unmount", "d")
    finally:
        for found in api.mounts():
            api.unmount(found["id"], discard=True)
        api.stop()
