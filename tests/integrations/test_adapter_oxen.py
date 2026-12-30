"""Oxen: against a stand-in for the parts of `oxenai` the reader uses, and against a repository the real package wrote
when AV_TEST_OXEN names one (run in a Linux container)."""
import os
import sys
import types
from pathlib import Path

import pytest

from av_integrations import adapters
from av_integrations.adapters import oxen as module
from av_integrations.adapters.oxen import OxenSource
from av_plugin_sdk.context import Context
from av_plugin_sdk.errors import Damaged, NotFound, Unsupported
from av_plugin_sdk.testing import SourceConformance
from av_plugin_sdk.types import FileItem, Scope
from golden_case import Golden


def commit(identifier, message, second, *parents):
    return types.SimpleNamespace(id=identifier, message=message, author="ann", email="a@b", parent_ids=list(parents),
                                 timestamp=f"2026-01-01 10:00:0{second}.5 +00:00:00")


HISTORY = {"c1": commit("c1", "first", 1), "c2": commit("c2", "second", 2, "c1"), "c3": commit("c3", "third", 3, "c2")}
TREES = {"c1": {"data/a.csv": b"1"}, "c2": {"data/a.csv": b"1", "b.txt": b"b"},
         "c3": {"data/a.csv": b"12", "c.txt": b"c"}}
LOGS = {"main": ["c2", "c1"], "side": ["c3", "c2", "c1"]}


class Repo:
    def __init__(self, path):
        assert (Path(path) / ".oxen" / "HEAD").is_file()
        self.path, self.branch = Path(path), "main"

    def branches(self):
        return [types.SimpleNamespace(name=n, commit_id=c[0]) for n, c in LOGS.items()]

    def checkout(self, name):
        self.branch = name

    def log(self):
        return [HISTORY[i] for i in LOGS[self.branch]]

    def restore(self, path, source):
        for name, data in TREES[source].items():
            (self.path / name).parent.mkdir(parents=True, exist_ok=True)
            (self.path / name).write_bytes(data)


@pytest.fixture
def library(monkeypatch):
    package = types.ModuleType("oxen")
    package.Repo = Repo
    monkeypatch.setitem(sys.modules, "oxen", package)


@pytest.fixture
def repository(tmp_path):
    (tmp_path / "project" / ".oxen").mkdir(parents=True)
    (tmp_path / "project" / ".oxen" / "HEAD").write_text("main", encoding="utf-8")
    return tmp_path / "project"


class TestConformance(Golden, SourceConformance):
    @pytest.fixture(autouse=True)
    def _sample(self, library, repository):
        self.where = str(repository)

    def make_source(self, ctx):
        return OxenSource(ctx)

    def location(self):
        return self.where


def test_commits_branches_and_trees(library, repository, tmp_path):
    source = OxenSource(Context(temporary=tmp_path / "work"))
    seen = source.inspect(str(repository), Scope())
    assert seen.revisions == 3 and seen.files == 3 and seen.refs == ("heads/main", "heads/side")
    first, second, third = source.revisions(Scope())
    assert first.time == "2026-01-01T10:00:01Z" and third.parents == ("c2",) and third.author.email == "a@b"
    assert [i.path for i in source.files("c3")] == ["c.txt", "data/a.csv"]
    assert [i.path for i in source.files("c2")] == ["b.txt", "data/a.csv"]
    [item] = [i for i in source.files("c3") if i.path == "data/a.csv"]
    assert source.open(item).read() == b"12" and source.open(item, 1).read() == b"2"
    assert [r.id for r in source.revisions(Scope(history=False))] == ["c2", "c3"]
    assert [r.id for r in source.revisions(Scope(), after="c1")] == ["c2", "c3"]
    assert [r.id for r in source.revisions(Scope(since="2026-01-01T10:00:02Z"))] == ["c2", "c3"]
    with pytest.raises(NotFound, match="not there"):
        list(source.files("zz"))
    with pytest.raises(NotFound):
        source.open(FileItem("../x", 1, key="c3"))
    source.close()
    assert not (tmp_path / "work" / "oxen").exists()
    assert sorted(p.name for p in repository.rglob("*")) == [".oxen", "HEAD"]


def test_times_and_order():
    assert module._time("2026-01-01 10:00:00 +02:00:00") == "2026-01-01T08:00:00Z"
    assert module._time("yesterday") == ""
    circle = {"a": commit("a", "", 1, "b"), "b": commit("b", "", 2, "a")}
    with pytest.raises(Damaged, match="circle"):
        module._MAX, before = 3, module._MAX
        try:
            module._parents_first(circle)
        finally:
            module._MAX = before


def test_too_many_commits(library, repository, monkeypatch):
    monkeypatch.setattr(module, "_MAX", 1)
    with pytest.raises(Damaged, match="more than 1"):
        OxenSource().inspect(str(repository), Scope())


def test_what_is_refused(repository, tmp_path, monkeypatch):
    assert adapters.create("oxen").detect(str(tmp_path)) is None
    with pytest.raises(NotFound, match="no Oxen"):
        OxenSource().inspect(str(tmp_path), Scope())
    with pytest.raises(NotFound, match="was opened"):
        list(OxenSource().revisions(Scope()))
    monkeypatch.setitem(sys.modules, "oxen", None)
    with pytest.raises(Unsupported, match="oxenai"):
        OxenSource().inspect(str(repository), Scope())


def test_a_repository_oxen_wrote():
    where = os.environ.get("AV_TEST_OXEN")
    if not where:
        pytest.skip("AV_TEST_OXEN is not set")
    before = {p: p.read_bytes() for p in Path(where).rglob("*") if p.is_file()}
    source = OxenSource()
    try:
        source.inspect(where, Scope())
        by_message = {r.message: r for r in source.revisions(Scope())}
        assert set(by_message) == {"first", "second", "third"}
        assert by_message["third"].parents == (by_message["second"].id,)
        assert by_message["third"].refs == ("heads/side",) and by_message["second"].refs == ("heads/main",)
        assert [i.path for i in source.files(by_message["first"].id)] == ["data/a.csv"]
        items = {i.path: i for i in source.files(by_message["third"].id)}
        assert set(items) == {"data/a.csv", "b.txt", "c.txt"} and source.open(items["c.txt"]).read() == b"c"
    finally:
        source.close()
    assert {p: p.read_bytes() for p in Path(where).rglob("*") if p.is_file()} == before


def test_a_merge_lists_each_commit_once():
    merged = {"a": commit("a", "", 3), "b": commit("b", "", 2, "a"), "c": commit("c", "", 1, "a", "b")}
    assert [x.id for x in module._parents_first(merged)] == ["a", "b", "c"]


def test_leftovers_of_a_broken_restore_are_cleared(library, repository, tmp_path):
    source = OxenSource(Context(temporary=tmp_path / "work"))
    source.inspect(str(repository), Scope(history=False))
    copy = tmp_path / "work" / "oxen" / "copy"
    (copy / "stray.txt").write_bytes(b"x")
    (copy / "half").mkdir()
    assert [i.path for i in source.files("c1")] == ["data/a.csv"]
    source.close()
