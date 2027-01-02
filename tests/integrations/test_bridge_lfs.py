"""`av bridge` with the real `git` and `git-lfs`: push, clone elsewhere, pull."""
import hashlib
import io
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner

from av_areas.integrations.command import bridge as cmd_bridge
from av_areas.integrations.service import bridges
from av_cli import core
from av_cli.main import cli
from av_core.errors import AVError
from av_integrations.bridges import lfs
from av_integrations.bridges.store import BridgeError, Store, oid_name
from _engine_patch import patch_engine  # noqa: E402

pytestmark = pytest.mark.skipif(not shutil.which("git-lfs"), reason="needs git-lfs")

PACKAGE_PATHS = [str(Path(__file__).resolve().parents[2] / part) for part in ("python", "packaging/aether-vault-plugin-sdk", ".")]


@pytest.fixture(autouse=True)
def _environment(monkeypatch, tmp_path):
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(PACKAGE_PATHS))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    (tmp_path / "gitconfig").write_text("[user]\n name = T\n email = t@example.invalid\n[init]\n defaultBranch = main\n",
                                        encoding="utf-8")


def git(folder, *args):
    done = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, encoding="utf-8", errors="replace")
    assert done.returncode == 0, done.stderr + done.stdout
    return done.stdout.strip()


def run(folder, monkeypatch, *args, **kwargs):
    monkeypatch.chdir(folder)
    return CliRunner().invoke(cli, list(args), **kwargs)


@pytest.fixture
def project(tmp_path):
    remote, work = tmp_path / "remote.git", tmp_path / "work"
    git(tmp_path, "init", "--bare", str(remote))
    git(tmp_path, "init", str(work))
    git(work, "remote", "add", "origin", str(remote))
    return remote, work


def test_push_clone_pull_through_av(project, tmp_path, monkeypatch):
    remote, work = project
    store = tmp_path / "vault"
    done = run(work, monkeypatch, "--output", "json", "bridge", "setup", "git-lfs", "--repo", str(store), "--yes")
    assert done.exit_code == 0, done.output
    git(work, "lfs", "track", "*.bin")
    data = {name: os.urandom(200_000) for name in ("a.bin", "b.bin")}
    for name, content in data.items():
        (work / name).write_bytes(content)
    git(work, "add", ".")
    git(work, "commit", "-m", "models")
    git(work, "push", "origin", "main")

    held = Store(store, "git-lfs")
    oids = [hashlib.sha256(content).hexdigest() for content in data.values()]
    assert all(held.entry(oid_name(oid)) for oid in oids) and held._tip(held.pending) is None
    assert len(held._tree(held._tip(held.branch))) == 2
    assert not list((remote / "lfs").rglob(oids[0]))  # nothing went to the old place

    clone = tmp_path / "clone"
    monkeypatch.setenv("GIT_LFS_SKIP_SMUDGE", "1")
    git(tmp_path, "clone", str(remote), str(clone))
    monkeypatch.delenv("GIT_LFS_SKIP_SMUDGE")
    done = run(clone, monkeypatch, "bridge", "setup", "git-lfs", "--repo", str(store), "--yes")
    assert done.exit_code == 0 and "git lfs pull" in done.output
    git(clone, "lfs", "pull")
    assert {name: (clone / name).read_bytes() for name in data} == data

    assert json.loads(run(clone, monkeypatch, "--output", "json", "bridge", "status").output)["data"]["git-lfs"]["active"]
    assert "stores in" in run(clone, monkeypatch, "bridge", "status").output
    assert run(clone, monkeypatch, "bridge", "remove", "git-lfs").exit_code == 0
    assert "not bridged" in run(clone, monkeypatch, "bridge", "status").output
    done = run(clone, monkeypatch, "--output", "json", "bridge", "remove", "git-lfs")
    assert json.loads(done.output)["data"] == {"removed": "git-lfs"}
    assert subprocess.run(["git", "-C", str(clone), "config", "--local", "--get-regexp", "aether|av\\."],
                          capture_output=True).stdout == b""


def test_setup_asks_and_keeps_the_agent_that_was_there(project, monkeypatch):
    _, work = project
    git(work, "config", "lfs.standalonetransferagent", "other")
    done = run(work, monkeypatch, "--output", "json", "bridge", "setup", "git-lfs")
    assert done.exit_code != 0 and "lfs.standalonetransferagent" in done.output
    monkeypatch.setattr(cmd_bridge, "_at_terminal", lambda: True)
    assert run(work, monkeypatch, "bridge", "setup", "git-lfs", input="n\n").exit_code != 0
    assert git(work, "config", "lfs.standalonetransferagent") == "other"
    assert run(work, monkeypatch, "bridge", "setup", "git-lfs", input="y\n").exit_code == 0
    assert (work / ".av").is_dir()
    assert run(work, monkeypatch, "bridge", "remove", "git-lfs").exit_code == 0
    assert git(work, "config", "lfs.standalonetransferagent") == "other"


def test_where_it_cannot_work(tmp_path, project, monkeypatch):
    _, work = project
    outside = tmp_path / "plain"
    outside.mkdir()
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    assert "inside the Git project" in run(outside, monkeypatch, "bridge", "setup", "git-lfs", "--yes").output
    assert "not bridged" in run(outside, monkeypatch, "bridge", "status").output
    monkeypatch.setattr(bridges.shutil, "which", lambda name: None if name == "git-lfs" else name)
    assert "git-lfs is not installed" in run(work, monkeypatch, "bridge", "setup", "git-lfs", "--yes").output
    monkeypatch.setattr(bridges.shutil, "which", lambda name: None)
    assert "git is not installed" in run(work, monkeypatch, "bridge", "setup", "git-lfs", "--yes").output


def test_a_failing_git_command_is_reported(project, monkeypatch):
    _, work = project
    monkeypatch.chdir(work)
    with pytest.raises(AVError, match="git no-such-command failed"):
        bridges._git(work, "no-such-command")


@pytest.fixture
def vault(tmp_path):
    root = tmp_path / "v"
    root.mkdir()
    core._init_repo_structure(root)
    return root


def blob(tmp_path, name, content):
    path = tmp_path / name
    path.write_bytes(content)
    return hashlib.sha256(content).hexdigest(), path


def talk(vault, tmp_path, *requests):
    out = io.StringIO()
    lfs.serve(vault, [json.dumps(r) + "\n" for r in requests] + ["\n"], out, tmp_path / "tmp")
    return [json.loads(line) for line in out.getvalue().splitlines()]


def test_the_agent_stores_checks_and_returns(vault, tmp_path):
    oid, path = blob(tmp_path, "x", b"content")
    answers = talk(vault, tmp_path, {"event": "init"}, {"event": "upload", "oid": oid, "size": 7, "path": str(path)},
                   {"event": "upload", "oid": oid, "size": 7, "path": str(path)}, {"event": "download", "oid": oid, "size": 7},
                   {"event": "terminate"}, {"event": "upload"})
    assert answers[0] == {} and [a["event"] for a in answers[1:]] == ["progress", "complete"] * 3
    assert Path(answers[-1]["path"]).read_bytes() == b"content"

    wrong = talk(vault, tmp_path, {"event": "init"}, {"event": "upload", "oid": "0" * 64, "size": 7, "path": str(path)},
                 {"event": "download", "oid": "1" * 64, "size": 1}, {"event": "upload", "oid": "../x", "size": 1, "path": str(path)})
    assert [w["error"]["code"] for w in wrong[1:]] == [2, 2, 2]
    assert "does not match" in wrong[1]["error"]["message"] and "not stored" in wrong[2]["error"]["message"]


def test_a_session_that_stopped_is_folded_by_the_next_one(vault, tmp_path):
    store = Store(vault, "git-lfs")
    oids = []
    for content in (b"one", b"two"):
        oid, path = blob(tmp_path, content.decode(), content)
        store.add(oid_name(oid), path, expected=oid)
        oids.append(oid)
    assert store._tip(store.pending) and not store._tip(store.branch)
    talk(vault, tmp_path, {"event": "init"})
    assert store._tip(store.pending) is None and all(store.entry(oid_name(oid)) for oid in oids)
    assert store.fold() == 0
    oid, path = blob(tmp_path, "three", b"three")
    store.add(oid_name(oid), path, expected=oid)
    assert store.fold() == 1 and len(store._tree(store._tip(store.branch))) == 3


def test_damage_and_a_moved_branch(vault, tmp_path, monkeypatch):
    store = Store(vault, "git-lfs")
    oid, path = blob(tmp_path, "x", b"content")
    real = core.commit_tree_changes
    calls = []

    def moved(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise core.BranchMovedError("moved")
        return real(*args, **kwargs)

    patch_engine(monkeypatch, "commit_tree_changes", moved)
    store.add(oid_name(oid), path, expected=oid)
    assert len(calls) == 2
    patch_engine(monkeypatch, "commit_tree_changes", lambda *a, **k: (_ for _ in ()).throw(core.BranchMovedError("moved")))
    other, other_path = blob(tmp_path, "y", b"other")
    with pytest.raises(core.BranchMovedError):
        store.add(oid_name(other), other_path, expected=other)

    held = core.load_config(vault) and vault / ".av" / "objects" / oid[:2] / oid[2:]
    held.write_bytes(b"spoiled")
    target = tmp_path / "out"
    with pytest.raises(BridgeError, match="damaged"):
        store.write(oid_name(oid), target, expected=oid)
    assert not target.exists()
    held.unlink()
    with pytest.raises(BridgeError, match="missing"):
        store.write(oid_name(oid), target, expected=oid)


def test_what_the_agent_refuses(tmp_path, vault):
    out = io.StringIO()
    lfs.serve(tmp_path / "nowhere", ['{"event": "init"}\n'], out, tmp_path)
    assert "not an AV repository" in json.loads(out.getvalue())["error"]["message"]
    with pytest.raises(BridgeError, match="before `init`"):
        talk(vault, tmp_path, {"event": "upload"})


def test_the_agent_command_of_git_lfs(project, monkeypatch):
    _, work = project
    core._init_repo_structure(work)
    done = run(work, monkeypatch, "bridge", "lfs-agent", input='{"event": "init"}\n{"event": "terminate"}\n')
    assert done.exit_code == 0 and done.output.strip() == "{}"


def test_without_a_terminal_nobody_is_asked(monkeypatch):
    monkeypatch.setattr(cmd_bridge.sys, "stdin", io.StringIO())
    assert cmd_bridge._at_terminal() is False
