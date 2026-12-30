"""A real DVC project made with the real `dvc`, two commits with different data."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from av_integrations import adapters
from av_integrations.adapters.dvc import DvcSource
from av_integrations.core.yamlfile import load_yaml
from av_plugin_sdk.errors import Damaged, NotFound, Unsupported
from av_plugin_sdk.testing import SourceConformance
from av_plugin_sdk.types import FileItem, Scope
from golden_case import Golden

pytest.importorskip("dvc")
pytest.importorskip("yaml")
pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="git is not installed")

ENV = {"GIT_AUTHOR_NAME": "Ada", "GIT_AUTHOR_EMAIL": "ada@example.invalid", "GIT_COMMITTER_NAME": "Ada",
       "GIT_COMMITTER_EMAIL": "ada@example.invalid", "DVC_NO_ANALYTICS": "1", "DVC_EXP_AUTO_PUSH": "0"}


def run(root, *command):
    done = subprocess.run(command, cwd=root, capture_output=True, text=True, env={**os.environ, **ENV})
    assert done.returncode == 0, done.stderr


def dvc(root, *args):
    run(root, sys.executable, "-m", "dvc", *args)


def writable(folder):
    """DVC keeps its cache read-only, which Windows does not delete."""
    for path in Path(folder).rglob("*"):
        if path.is_file():
            path.chmod(0o644)


def remove(folder):
    writable(folder)
    shutil.rmtree(folder)


def commit(root, message):
    run(root, "git", "add", "-A")
    run(root, "git", "commit", "-q", "-m", message)


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    base = tmp_path_factory.mktemp("dvc")
    root = base / "project"
    root.mkdir()
    run(root, "git", "init", "-q", "-b", "main")
    dvc(root, "init", "-q")
    for written in (root / ".dvc" / ".gitignore", root / ".dvcignore"):  # text mode: CRLF on Windows only
        written.write_bytes(written.read_bytes().replace(b"\r\n", b"\n"))
    (root / "data").mkdir()
    (root / "data" / "a.txt").write_bytes(b"first\n")
    (root / "data" / "b.bin").write_bytes(bytes(range(200)))
    (root / "model.pt").write_bytes(b"model one")
    dvc(root, "add", "-q", "data", "model.pt")
    commit(root, "one")
    (root / "model.pt").write_bytes(b"model two, longer")
    dvc(root, "add", "-q", "model.pt")
    commit(root, "two")
    return root


@pytest.fixture
def project(made, tmp_path):
    root = tmp_path / "project"
    shutil.copytree(made, root)
    return root


class TestConformance(Golden, SourceConformance):
    @pytest.fixture(autouse=True)
    def _sample(self, project):
        self.project = project

    def make_source(self, context):
        return DvcSource(context)

    def location(self):
        return str(self.project)


def source(root):
    found = DvcSource()
    found.inspect(str(root), Scope())
    return found


def files(found, position):
    revision = list(found.revisions(Scope()))[position]
    return {item.path: item for item in found.files(revision.id)}


def read(found, item, offset=0):
    with found.open(item, offset) as data:
        return data.read()


def test_every_commit_has_its_data(project):
    assert adapters.detect(str(project))[0] == "dvc"
    found = source(project)
    first, second = files(found, 0), files(found, 1)
    assert read(found, first["model.pt"]) == b"model one"
    assert read(found, second["model.pt"]) == b"model two, longer"
    assert read(found, first["data/a.txt"]) == b"first\n" and read(found, first["data/b.bin"], 190) == bytes(range(190, 200))
    assert first["model.pt"].hashes == {"md5": hashlib.md5(b"model one").hexdigest()}
    assert "model.pt.dvc" in first and "data.dvc" in first
    seen = found.inspect(str(project), Scope())
    assert seen.platform == "dvc" and seen.warnings == ()


def test_a_newer_lock_schema_is_read_and_named(project):
    (project / "dvc.lock").write_text("schema: '9.0'\nstages: {}\n", encoding="utf-8")
    commit(project, "newer")
    [warning] = source(project).inspect(str(project), Scope()).warnings
    assert warning.code == "newer-format" and "9.0" in warning.message


def test_missing_data_is_named_and_a_remote_is_used(project, tmp_path):
    remote = tmp_path / "remote"
    dvc(project, "remote", "add", "-q", "-d", "store", str(remote))
    shutil.copytree(project / ".dvc" / "cache", remote)  # a remote has the layout of the cache
    remove(project / ".dvc" / "cache")
    found = source(project)
    first = files(found, 0)
    assert read(found, first["model.pt"], 6) == b"one" and read(found, first["data/a.txt"]) == b"first\n"
    remove(remote)
    found = source(project)
    seen = found.inspect(str(project), Scope())
    assert {w.code for w in seen.warnings} == {"dvc-missing"}
    missing = files(found, 1)
    for name in ("model.pt", "data"):
        with pytest.raises(NotFound, match="dvc fetch|DVC cache"):
            found.open(missing[name])
    with pytest.raises(NotFound):
        found.open(FileItem("x", 1, key="dvc:" + "0" * 32))


def test_the_layout_before_dvc_3_and_a_configured_cache(project):
    old = project / "elsewhere"
    shutil.move(str(project / ".dvc" / "cache" / "files" / "md5"), str(old))
    with open(project / ".dvc" / "config.local", "w", encoding="utf-8") as handle:
        handle.write("[cache]\n    dir = ../elsewhere\n")
    found = source(project)
    item = files(found, 0)["model.pt"]
    assert item.hashes == {} and read(found, item) == b"model one"


def test_hostile_and_damaged_files(project):
    found = source(project)
    assert list(found._outputs({"d.dvc": b"outs:\n- {md5: abc, path: ../../x}\n"})) == []
    assert list(found._outputs({"sub/d.dvc": b"wdir: w\nouts:\n- {md5: abc, path: f}\n"})) == [("sub/w/f", "abc")]
    lock = b"schema: '2.0'\nstages:\n  train:\n    outs:\n    - {path: m, md5: abc}\n    - {path: n}\n  broken: 3\n"
    assert list(found._outputs({"dvc.lock": lock, "old/dvc.lock": b"stages: []\n"})) == [("m", "abc")]
    with pytest.raises(Damaged, match="not an MD5"):
        found._places("../../etc")
    with pytest.raises(Damaged, match="not valid YAML"):
        load_yaml(b"a: [", "x.dvc")
    assert load_yaml(b"- 1", "x.dvc") == {}
    with pytest.raises(Damaged, match="too large"):
        load_yaml(b" " * (16 * 1024 * 1024 + 1), "x.dvc")
    cache = project / ".dvc" / "cache" / "files" / "md5"
    for listing, needle in ((b"[1]", "another form"), (json.dumps([{"relpath": "../x", "md5": "0" * 32}]).encode(), "leads out")):
        digest = hashlib.md5(listing).hexdigest()
        target = cache / digest[:2] / (digest[2:] + ".dir")
        target.parent.mkdir(exist_ok=True)
        target.write_bytes(listing)
        with pytest.raises(Damaged, match=needle):
            list(found._data("d", digest + ".dir"))
    writable(cache)
    target.write_bytes(b"changed")
    with pytest.raises(Damaged, match="damaged in the cache"):
        list(found._data("d", digest + ".dir"))
    (project / ".dvc" / "config").write_text("not an ini", encoding="utf-8")
    with pytest.raises(Damaged, match="cannot be read"):
        found._config()


def test_an_unusable_remote_and_no_yaml(project, monkeypatch):
    (project / ".dvc" / "config").write_text("[core]\n    remote = r\n['remote \"r\"']\n    url = ftp://nowhere/x\n",
                                             encoding="utf-8")
    remove(project / ".dvc" / "cache")
    assert source(project)._locate("0" * 32) is None
    assert DvcSource().detect(str(project / "data")) is None
    monkeypatch.setitem(sys.modules, "yaml", None)
    with pytest.raises(Unsupported, match="PyYAML"):
        load_yaml(b"a: 1", "x.dvc")


def test_a_scalar_document_a_twice_tracked_path_and_a_missing_entry_of_a_folder(project):
    found = source(project)
    first = files(found, 0)
    listing = first["data/a.txt"].key.split(":")[1]
    cache = project / ".dvc" / "cache" / "files" / "md5"
    remove_one = cache / listing[:2] / listing[2:]
    writable(cache)
    remove_one.unlink()
    again = files(source(project), 0)
    assert again["data/a.txt"].key == f"dvc-missing:{listing}" and again["data/b.bin"].key.startswith("dvc:")
    assert list(found._outputs({"a.dvc": b"outs:\n- {md5: abc, path: f}\n- just text\n"})) == [("f", "abc")]


def test_a_remote_without_the_object_a_huge_dvc_file_and_a_path_tracked_twice(project, tmp_path, monkeypatch):
    from av_integrations.adapters import dvc as module

    (tmp_path / "empty").mkdir()
    (project / ".dvc" / "config").write_text("[core]\n    remote = r\n['remote \"r\"']\n    url = ../../empty\n",
                                             encoding="utf-8")
    assert source(project)._locate("0" * 32) is None
    found = source(project)
    tip = list(found.revisions(Scope()))[1].id
    monkeypatch.setattr(found, "_outputs", lambda documents: iter([("model.pt.dvc", "0" * 32), ("twice", "0" * 32),
                                                                   ("twice", "0" * 32)]))
    assert [i.path for i in found.files(tip)].count("twice") == 1
    monkeypatch.undo()
    monkeypatch.setattr(module, "_DOCUMENT_LIMIT", 4)
    with pytest.raises(Damaged, match="too large"):
        list(found.files(tip))


class TestDvc2Conformance(TestConformance):
    """The same project with the cache as DVC 2 kept it."""

    @pytest.fixture(autouse=True)
    def _sample(self, project):
        cache = project / ".dvc" / "cache"
        writable(cache)
        for folder in (cache / "files" / "md5").iterdir():
            shutil.move(str(folder), str(cache / folder.name))
        shutil.rmtree(cache / "files")
        self.project = project
