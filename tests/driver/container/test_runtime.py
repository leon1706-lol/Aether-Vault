"""`bind`, `helper` and `staged` with a stand-in container engine, and clean-up that only touches what a job made."""
from __future__ import annotations

import json
import subprocess

import pytest
from click.testing import CliRunner

from av_cli.main import cli
from av_driver.container import runtime
from av_driver.errors import DriverError


@pytest.fixture()
def versioned(repo):
    (repo / "a.txt").write_bytes(b"alpha\n")
    for args in (["add", "."], ["commit", "-m", "one", "--no-upload"]):
        assert CliRunner().invoke(cli, args).exit_code == 0
    return repo


class Engine:
    """Records every call; `answers` maps the first word (or `exec`/`inspect`) to (code, stdout)."""

    def __init__(self, **answers):
        self.calls, self.answers = [], answers

    def __call__(self, command, capture=True):
        self.calls.append(list(command[1:]))
        word = command[1] if command[1] != "image" else "image"
        answer = self.answers.get(word, (0, "cid1\n" if word in ("create", "ps") else ""))
        if isinstance(answer, list):
            answer = answer.pop(0) if len(answer) > 1 else answer[0]
        return subprocess.CompletedProcess(command, answer[0], answer[1], "boom" if answer[0] else "")

    def said(self, word):
        return [c for c in self.calls if c[0] == word]


def containers(engine, **kwargs):
    return runtime.Containers("docker", engine, **{"platform": "win32", **kwargs})


def local(path):
    return {"kind": "local", "root": str(path)}


def test_staged_copies_into_a_labelled_volume_and_cleans_up(versioned, driver_home):
    engine = Engine(run=(3, ""))
    copied = []

    def run(command, capture=True):
        if command[1] == "cp":
            from pathlib import Path

            copied.append(Path(command[2][:-2], "a.txt").read_bytes())
        return engine(command, capture)

    code = containers(run).run(local(versioned), "HEAD", "img", "/data", ["cat", "/data/a.txt"], mode="staged",
                               engine_args=["--network", "none"])
    assert code == 3 and copied == [b"alpha\n"]
    work = engine.said("run")[0]
    assert work[work.index("-v") + 1].endswith(":/data:ro") and work[-3:] == ["img", "cat", "/data/a.txt"]
    assert "--network" in work and any(a.startswith(runtime.LABEL + "=") for a in work)
    assert engine.said("volume")[0][1] == "create" and engine.said("volume")[-1][1:3] == ["rm", "-f"]
    assert not list((driver_home / "containers").glob("*"))


@pytest.mark.parametrize("at", ["data", "/", "/a:b"])
def test_the_folder_in_the_container_is_checked(versioned, at):
    with pytest.raises(DriverError, match="--at"):
        containers(Engine()).run(local(versioned), "HEAD", "img", at, [])


def test_prepare_keeps_the_job_until_cleanup(versioned, driver_home):
    engine = Engine()
    boxes = containers(engine)
    ready = boxes.prepare(local(versioned), "HEAD", "img", mode="staged")
    assert ready["mode"] == "staged" and ready["source"] == f"av-{ready['job']}"
    assert [j["mode"] for j in boxes.jobs()] == ["staged"]
    assert boxes.cleanup(lambda pid: False) == []  # nobody owns it: it stays until it is named
    assert boxes.cleanup(lambda pid: False, job="other") == []
    assert boxes.cleanup(lambda pid: False, job=ready["job"]) == [ready["job"]] and boxes.jobs() == []


def test_cleanup_removes_what_dead_processes_left(versioned):
    boxes = containers(Engine())
    mine = boxes.prepare(local(versioned), "HEAD", "img", mode="staged", owner=1)["job"]
    other = boxes.prepare(local(versioned), "HEAD", "img", mode="staged", owner=2)["job"]
    assert boxes.cleanup(lambda pid: pid == 2) == [mine]
    assert boxes.cleanup(lambda pid: True, everything=True) == [other]


def test_a_failed_copy_is_reported_and_leaves_nothing(versioned, driver_home):
    engine = Engine(cp=(1, ""))
    with pytest.raises(DriverError, match="cp failed: boom"):
        containers(engine).prepare(local(versioned), "HEAD", "img", mode="staged")
    assert engine.said("volume")[-1][1] == "rm" and not list((driver_home / "containers").glob("*"))


def test_auto_keeps_a_registry_token_on_the_host():
    seen = []

    class Watching(runtime.Containers):
        def _staged(self, job, repo, ref, image):
            seen.append("staged")
            return "vol"

        def _helper(self, *a):  # pragma: no cover - must not be asked
            raise AssertionError

    remote = {"kind": "remote", "url": "u", "project": "p", "token": "t"}
    assert Watching("docker", Engine(), platform="win32").prepare(remote, "main", "img")["mode"] == "staged"
    assert seen == ["staged"]
    with pytest.raises(DriverError, match="one of"):
        containers(Engine()).prepare(remote, "main", "img", mode="magic")


@pytest.fixture(autouse=True)
def job_folders_in_the_driver_home(monkeypatch):
    """Where the run folder is with XDG_RUNTIME_DIR set is tested in test_credential_place.py."""
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)


def helper_engine(status, **more):
    return Engine(exec=(0, json.dumps(status)), **more)


def test_helper_mounts_in_its_own_container_and_passes_the_token_as_a_file(driver_home):
    engine = helper_engine({"ok": True})
    boxes = containers(engine)
    remote = {"kind": "remote", "url": "https://r", "project": "p", "token": "secret-token"}
    ready = boxes.prepare(remote, "main", "img", mode="helper", options={"guarantee": "strict"})
    assert ready["source"] == f"{runtime.HOST_DIR}/{ready['job']}/data"
    started = engine.said("run")[0]
    assert "/dev/fuse" in started and "secret-token" not in " ".join(started)
    folder = driver_home / "containers" / ready["job"] / "run"
    spec = json.loads((folder / "spec.json").read_text())
    assert spec["credential_file"] == "/run/av/credential" and "token" not in spec["repo"] and spec["guarantee"] == "strict"
    assert (folder / "credential").read_text() == "secret-token"
    boxes.remove(ready["job"])
    assert engine.said("stop") and engine.said("run")[-1][-2:] == ["-rf", f"/h/{ready['job']}"]
    assert not folder.exists()


def test_helper_shares_a_local_repository_read_only(versioned):
    engine = helper_engine({"ok": True})
    ready = containers(engine).prepare(local(versioned), "HEAD", "img")  # auto on a desktop: helper first
    assert ready["mode"] == "helper" and f"{versioned}:/repo:ro" in engine.said("run")[0]


def test_auto_falls_back_when_the_helper_cannot(versioned, monkeypatch):
    engine = Engine(image=(1, ""))
    ready = containers(engine).prepare(local(versioned), "HEAD", "img")
    assert ready["mode"] == "staged" and "needs the image" in ready["tried"][0]
    refused = helper_engine({"ok": False, "reason": "access_denied", "error": "your company refuses"})
    with pytest.raises(DriverError, match="refuses"):
        containers(refused).prepare(local(versioned), "HEAD", "img")  # a refusal is never worked around


@pytest.mark.parametrize("running", [(1, ""), (0, "false\n")])
def test_a_helper_that_ends_is_reported(versioned, running):
    engine = Engine(exec=(1, ""), inspect=running)
    with pytest.raises(DriverError, match="did not mount"):
        containers(engine).prepare(local(versioned), "HEAD", "img", mode="helper")


def test_a_helper_is_waited_for(versioned, monkeypatch):
    monkeypatch.setattr(runtime.time, "sleep", lambda seconds: None)
    engine = Engine(exec=[(1, ""), (0, '{"ok": true}')], inspect=(0, "true\n"))
    assert containers(engine).prepare(local(versioned), "HEAD", "img", mode="helper")["mode"] == "helper"


def test_bind_mounts_on_the_host_on_linux(versioned, driver_home):
    done = []

    class Manager:
        def mount(self, spec):
            done.append(spec)
            return {"id": "m1"}

        def unmount(self, key):
            done.append(key)

    boxes = containers(Engine(), platform="linux", manager=Manager)
    ready = boxes.prepare(local(versioned), "HEAD", "img")
    assert ready["mode"] == "bind" and done[0]["shared"] and ready["source"] == done[0]["path"]
    boxes.remove(ready["job"])
    assert done[1] == "m1"
    with pytest.raises(DriverError, match="needs a Linux host"):
        containers(Engine()).prepare(local(versioned), "HEAD", "img", mode="bind")


def test_the_engine_is_found(monkeypatch):
    monkeypatch.setattr(runtime.shutil, "which", lambda name: name if name == "podman" else None)
    assert runtime.find_engine() == "podman" and runtime.Containers().engine == "podman"
    with pytest.raises(DriverError, match="docker is not installed"):
        runtime.find_engine("docker")
    monkeypatch.setattr(runtime.shutil, "which", lambda name: None)
    with pytest.raises(DriverError, match="neither"):
        runtime.find_engine()


def test_the_real_runner():
    import sys

    assert runtime._run([sys.executable, "-c", "print(1)"]).stdout.strip() == "1"
