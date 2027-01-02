"""`av driver container` and `av driver kubernetes`, with the container code and kubectl stubbed."""
from __future__ import annotations

import json
import subprocess

import pytest
from click.testing import CliRunner

from av_cli.main import cli
from av_driver.container import runtime
from av_driver.core import state
from av_areas.system.command.driver import base as driver_base


def av(*args, code=0):
    result = CliRunner().invoke(cli, list(args))
    assert result.exit_code == code, result.output
    return result


class Boxes:
    calls: list = []

    def __init__(self, engine=None, helper_image=None):
        Boxes.calls = [("engine", engine, helper_image)]

    def run(self, repo, ref, image, at, command, mode, options, engine_args):
        Boxes.calls.append((repo, ref, image, at, command, mode, options, list(engine_args)))
        return 5

    def prepare(self, repo, ref, image, mode, options):
        Boxes.calls.append((mode, options))
        return {"job": "j1", "mode": mode, "source": "av-j1", "tried": []}

    def cleanup(self, alive, job, everything):
        Boxes.calls.append((alive(-1) if job is None else job, everything))
        return ["j1"]


@pytest.fixture()
def boxes(repo, monkeypatch):
    monkeypatch.setattr(runtime, "Containers", Boxes)
    av("driver", "enable", "container")
    return Boxes


def test_the_module_has_to_be_enabled(repo):
    result = av("driver", "container", "cleanup", code=28)
    assert "av driver enable container" in result.output + result.stderr


def test_run_passes_everything_and_keeps_the_exit_code(boxes, repo):
    av("driver", "container", "run", "--image", "img", "--repo", ".", "--at", "/data", "--cache-limit", "1G",
       "--engine-arg=--network=none", "--", "cat", "-n", "/data/a", code=5)
    spec, ref, image, at, command, mode, options, extra = boxes.calls[1]
    assert spec == {"kind": "local", "root": str(repo)} and (ref, image, at, mode) == ("HEAD", "img", "/data", "auto")
    assert command == ["cat", "-n", "/data/a"] and options == {"cache_limit": "1G"} and extra == ["--network=none"]
    result = av("--output", "json", "driver", "container", "run", "--image", "i", "--repo", ".", "--at", "/d", code=5)
    assert json.loads(result.stdout)["data"] == {"exit_code": 5}


def test_a_registry_repository_is_resolved_by_the_command_line(boxes, monkeypatch):
    monkeypatch.setattr("av_sdk.driver_repo.remote_spec", lambda repo, root: {"kind": "remote", "named": repo})
    av("driver", "container", "run", "--image", "i", "--repo", "remote://m", "--at", "/d", code=5)
    assert boxes.calls[1][0] == {"kind": "remote", "named": "remote://m"}


def test_mount_and_cleanup(boxes):
    out = av("driver", "container", "mount", "--image", "img", "--repo", ".").output
    assert "-v av-j1:/data:ro" in out and "cleanup --job j1" in out and boxes.calls[1][0] == "staged"
    av("driver", "container", "mount", "--image", "img", "--repo", ".", "--mode", "helper")
    assert boxes.calls[1][0] == "helper"
    assert "lives only as long" in av("driver", "container", "mount", "--image", "i", "--repo", ".", "--mode", "bind", code=15).output
    assert "Removed 1 job" in av("driver", "container", "cleanup").output
    av("driver", "container", "cleanup", "--job", "j1", "--engine", "docker")
    assert boxes.calls[1] == ("j1", False)
    assert state.load()["modules"].count("container") == 1


def test_manifest_is_a_pod_that_reads_the_version(repo):
    data = json.loads(av("--output", "json", "driver", "kubernetes", "manifest", "--server", "https://r", "--project", "p").stdout)
    volume = data["data"]["manifest"]["spec"]["volumes"][0]["csi"]
    assert volume["driver"] == "csi.aether-vault.io" and volume["volumeAttributes"] == {"server": "https://r", "ref": "main", "project": "p"}
    assert "HostToContainer" in av("driver", "kubernetes", "manifest", "--server", "s").output


def test_status_reads_the_cluster(repo, monkeypatch):
    pods = {"items": [{"metadata": {"name": "av-csi-node-x", "namespace": "av-csi"}, "spec": {"nodeName": "n1"}, "status": {"phase": "Running"}}]}
    answers = iter([(0, json.dumps(pods), ""), (0, '{"items": []}', ""), (1, "", "no such context"), OSError("no kubectl")])

    def kubectl(command, **kwargs):
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return subprocess.CompletedProcess(command, *answer)

    monkeypatch.setattr(driver_base.subprocess, "run", kubectl)
    assert "av-csi/av-csi-node-x  Running  n1" in av("driver", "kubernetes", "status", "--context", "kind-x").output
    assert "not installed" in av("driver", "kubernetes", "status").output
    assert "no such context" in av("driver", "kubernetes", "status", code=15).output
    assert "is kubectl installed" in av("driver", "kubernetes", "status", code=15).output
