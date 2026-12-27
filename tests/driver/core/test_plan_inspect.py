"""`av fs plan`, `av driver fs inspect`, `av config --blocklists` and `av fs receipt --attach-run`."""
from __future__ import annotations

import json

import pytest
from click.testing import CliRunner

from av_cli.main import cli


def av(*args, code=0):
    result = CliRunner().invoke(cli, ["--output", "json", *args])
    assert result.exit_code == code, result.output
    return json.loads(result.output)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    CliRunner().invoke(cli, ["init", "--mode", "local", "--yes", "--no-repl"])
    (tmp_path / "a.txt").write_bytes(b"hello\n")
    (tmp_path / "big.bin").write_bytes(bytes(17 << 20))
    av("add", ".")
    av("commit", "-m", "first")
    return tmp_path


def test_plan_says_what_would_be_downloaded(repo):
    data = av("fs", "plan", "--repo", str(repo))["data"]
    assert data["files"] == 2 and data["bytes"] == (17 << 20) + 6 and data["download_bytes"] == 0
    assert data["local_pieces"] == data["pieces"]
    only = av("fs", "plan", "--repo", str(repo), "--path", "a.txt")["data"]
    assert only["bytes"] == 6
    assert "To download" in CliRunner().invoke(cli, ["fs", "plan", "--repo", str(repo)]).output


def test_inspect_says_what_partial_access_there_is(repo):
    big = av("driver", "fs", "inspect", "big.bin")["data"]
    small = av("driver", "fs", "inspect", "a.txt")["data"]
    assert small["kind"] == "whole" and small["partial_access"] == "the whole file before the first byte"
    assert big["kind"] in ("chunked", "whole")
    av("driver", "fs", "inspect", "nothing.txt", code=15)


def test_block_lists_can_be_switched_off(repo):
    assert av("config")["data"]["blocklists"] == "off"  # the default until the owner decides
    av("config", "--blocklists", "on")
    assert av("config")["data"]["blocklists"] == "on"
    av("config", "--blocklists", "off")
    assert av("config")["data"]["blocklists"] == "off"
    (repo / "other.bin").write_bytes(b"\x01" * (17 << 20))
    av("add", "other.bin")
    av("commit", "-m", "second")
    assert av("driver", "fs", "inspect", "other.bin")["data"]["block_checksums"] is False
    assert "Block lists   : off" in CliRunner().invoke(cli, ["config"]).output
    assert "for new commits" in CliRunner().invoke(cli, ["config", "--blocklists", "on"]).output


def test_a_receipt_is_committed_under_a_run(repo, monkeypatch):
    from av_driver import api

    document = {"repository": str(repo), "files": [], "signature": {"s": 1}}
    monkeypatch.setattr(api, "receipt", lambda target: dict(document))
    monkeypatch.setenv("AV_CLIENT_EDITION", "main")
    data = av("fs", "receipt", "m1", "--attach-run", "run/1")["data"]
    assert data["attached"]["path"] == "receipts/run-1.json" and data["attached"]["commit"]
    assert data["attached"]["branch"] == "receipts-run-1"
    assert (repo / ".av" / "refs" / "heads" / "receipts-run-1").read_text().strip() == data["attached"]["commit"]
    assert not (repo / "receipts").exists()  # the working folder and its branch are left alone
    monkeypatch.setattr(api, "receipt", lambda target: {"files": [], "signature": {"s": 1}})
    av("fs", "receipt", "m1", "--attach-run", "r", code=15)
    monkeypatch.setenv("AV_CLIENT_EDITION", "lite")
    av("fs", "receipt", "m1", "--attach-run", "r", code=27)
