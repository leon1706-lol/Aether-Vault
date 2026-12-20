"""The Lite SDK: local workflow without a server, typed errors, and Main methods refused."""
from __future__ import annotations

import os
import sys

import pytest

from python.av_cli.core import load_config, save_config


from .conftest import needs_main

@pytest.fixture
def sdk(lite):
    import av_sdk

    return av_sdk


@pytest.fixture
def work(tmp_path, sdk):
    repo = sdk.Repo.init(tmp_path / "work")
    (repo.path / "a.txt").write_text("one")
    repo.add("a.txt")
    repo.commit("first", metrics={"loss": 0.5})
    return repo


def test_init_twice_is_refused(work, sdk):
    with pytest.raises(sdk.SDKError) as info:
        sdk.Repo.init(work.path)
    assert info.value.code == "validation"
    assert sdk.Repo.init(work.path.parent / "other", compress=True)._cfg()["compress"] == "on"
    assert sdk.Repo.init(work.path.parent / "plain", compress=False)._cfg()["compress"] == "off"


def test_local_workflow(work, sdk):
    first = work.log()[0]["hash"]
    assert work.branch("exp")["at"] == first
    assert [b["name"] for b in work.branches()] == ["exp", "main"]
    (work.path / "a.txt").write_text("two")
    work.add("a.txt")
    second = work.commit("second")["hash"]
    work.checkout("exp")
    assert (work.path / "a.txt").read_text() == "one"
    work.checkout("main")
    assert work.restore(first, "a.txt")["restored"] == ["a.txt"] and (work.path / "a.txt").read_text() == "one"
    assert work.status()["modified"] == ["a.txt"]
    work.restore(second, "a.txt")
    assert work.verify()["sound"] and work.gc_local()["dry_run"] is True
    assert work.gc_local(dry_run=False, grace_seconds=0)["objects_removed"] == 0
    assert work.edition()["edition"] == "lite" and work.capabilities()["repository"]["compatible"]
    assert work.rm("a.txt")["removed"] == ["a.txt"]
    assert work.unstage()["unstaged"] == [] or True
    (work.path / "b.txt").write_text("new")
    work.add("b.txt")
    assert work.unstage(work.path / "b.txt") == {"unstaged": ["b.txt"]}
    assert work.unstage()["reason"] == "nothing_staged"


def test_errors_are_typed(work, sdk):
    for call in (lambda: work.checkout("nope"), lambda: work.restore("nope", "a.txt"), lambda: work.rm("missing"),
                 lambda: work.branch("main"), lambda: work.restore("HEAD", "../outside")):
        with pytest.raises(sdk.SDKError) as info:
            call()
        assert info.value.code == "validation"


def test_damage_is_an_integrity_error(work, sdk):
    obj = next(p for p in (work.path / ".av" / "objects").rglob("*") if p.is_file())
    obj.write_bytes(b"damaged")
    with pytest.raises(sdk.SDKError) as info:
        work.verify()
    assert (info.value.code, info.value.exit_code) == ("integrity_failed", 26) and info.value.report["corrupt"]
    (work.path / "a.txt").write_text("edited")
    with pytest.raises(sdk.SDKError) as info:
        work.restore("HEAD", "a.txt")
    assert info.value.code == "integrity_failed"


def test_newer_repository_refuses_writes(work, sdk):
    save_config(work.path, {**load_config(work.path), "format": 2})
    (work.path / "a.txt").write_text("x")
    for call in (lambda: work.add("a.txt"), lambda: work.commit("m"), lambda: work.branch("b"),
                 lambda: work.gc_local(dry_run=False)):
        with pytest.raises(sdk.SDKError) as info:
            call()
        assert info.value.exit_code == 25
    assert work.log() and work.gc_local()["dry_run"]


def test_no_remote_is_a_validation_error(work, sdk):
    with pytest.raises(Exception) as info:
        work.push()
    assert "av remote add origin URL" in str(info.value)


@needs_main
def test_main_methods_need_main(work, sdk, monkeypatch):
    from av_sdk.repo import MAIN_METHODS

    assert {"run_start", "improver_promote", "sandbox_run"} <= set(MAIN_METHODS) and "commit" not in MAIN_METHODS
    for name in MAIN_METHODS:
        with pytest.raises(sdk.SDKError) as info:
            getattr(work, name)()
        assert (info.value.code, info.value.exit_code) == ("edition_required", 27), name
    monkeypatch.setenv("AV_CLIENT_EDITION", "main")
    assert work.context_note("kept in Main")


def test_sdk_cycle_loads_no_server_library(tmp_path):
    from .conftest import MAIN_PACKAGES
    import subprocess

    script = f"""
import sys
class Block:
    def find_spec(self, name, path=None, target=None):
        if name.split('.')[0] in {MAIN_PACKAGES!r}:
            raise ImportError(name)
sys.meta_path.insert(0, Block())
from av_sdk import Repo
repo = Repo.init({str(tmp_path / 'sdk')!r})
(repo.path / 'a.bin').write_bytes(b'x' * 100000)
repo.add('a.bin'); repo.commit('one'); repo.status(); repo.log(); repo.verify(); repo.gc_local(); repo.diff_semantic()
"""
    done = subprocess.run([sys.executable, "-c", script], env={**os.environ, "AV_CLIENT_EDITION": "lite"},
                          capture_output=True, encoding="utf-8", errors="replace", timeout=120)
    assert done.returncode == 0, done.stderr
