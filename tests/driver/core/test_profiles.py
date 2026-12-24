"""`av fs mount --profile-name`: the registry's profile decides project, ref, mode and ceilings."""
from __future__ import annotations

import pytest
from click.testing import CliRunner

from av_cli import driver_repo
from av_cli.main import cli
from av_driver import api
from av_sdk import storage

PROFILE = {"name": "train", "project_id": "p1", "refs": ["v2", "main"], "mode": "overlay", "limits": {"cache_gb": 1, "bandwidth_mbps": 80}}
SPEC = {"kind": "remote", "url": "u", "project": "m", "token": "t"}


@pytest.fixture()
def registry(monkeypatch):
    rows = [dict(PROFILE)]

    class Repository:
        project_id = "p1"

        def driver_profiles(self):
            return rows

    monkeypatch.setattr(storage, "open_remote", lambda *a: Repository())
    return rows


def use(**options):
    given = options.pop("mode_given", False)
    return driver_repo.with_profile("train", SPEC, {"ref": None, "mode": "read-only", "cache_limit": None, "bandwidth": None, **options}, given)


def test_the_profile_fills_and_limits(registry):
    out = use()
    assert (out["ref"], out["mode"], out["cache_limit"], out["bandwidth"]) == ("v2", "overlay", 2**30, 10_000_000)
    own = use(ref="main", cache_limit="10M", bandwidth="1G", mode_given=True)
    assert (own["ref"], own["mode"], own["cache_limit"], own["bandwidth"]) == ("main", "read-only", 10_000_000, 10_000_000)
    registry[0]["limits"] = None
    assert use()["cache_limit"] is None and use(bandwidth="5M")["bandwidth"] == 5_000_000


@pytest.mark.parametrize("change,options,message", [
    ({"name": "other"}, {}, "no profile named"),
    ({"project_id": "p2"}, {}, "another project"),
    ({}, {"ref": "v9"}, "allows only"),
    ({"mode": "read-only"}, {"mode": "overlay", "mode_given": True}, "mounts read-only"),
])
def test_what_a_profile_refuses(registry, change, options, message):
    registry[0].update(change)
    with pytest.raises(storage.StorageError, match=message):
        use(**options)


def test_the_command_applies_it(repo, registry, monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(driver_repo, "remote_spec", lambda spec, root: SPEC)
    monkeypatch.setattr(api, "mount", lambda path, root, **options: seen.update(options) or {"path": path})
    run = CliRunner().invoke(cli, ["fs", "mount", str(tmp_path / "m"), "--repo", "remote://m", "--profile-name", "train"])
    assert run.exit_code == 0, run.output
    assert (seen["ref"], seen["mode"], seen["cache_limit"]) == ("v2", "overlay", 2**30)
    local = CliRunner().invoke(cli, ["fs", "mount", "m", "--repo", ".", "--profile-name", "train"])
    assert local.exit_code == 15 and "remote://" in local.output + local.stderr
    monkeypatch.setenv("AV_CLIENT_EDITION", "lite")
    assert CliRunner().invoke(cli, ["fs", "mount", "m", "--repo", "remote://m", "--profile-name", "train"]).exit_code == 27


def test_the_contract_lists_profiles(monkeypatch):
    class Answer:
        def __init__(self, code):
            self.status_code = code

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError("down")

        def json(self):
            return [PROFILE]

    codes = iter([200, 404, 500])

    class Client:
        server_url, _timeout = "u", 1

        class session:
            headers: dict = {}

            @staticmethod
            def get(url, timeout):
                return Answer(next(codes))

    remote = storage.RemoteRepository(Client(), {"project_id": "p1"}, {})
    assert remote.driver_profiles() == [PROFILE] and remote.driver_profiles() == []
    with pytest.raises(storage.StorageError):
        remote.driver_profiles()
