"""Aim: against a stand-in for the parts of the `aim` package the reader uses (every system), and against a repository the
real package wrote when AV_TEST_AIM is set (run in a Linux container)."""
import json
import math
import os
import sys
import types
from pathlib import Path

import pytest

from av_integrations import adapters
from av_integrations.adapters.aim import AimSource
from av_plugin_sdk.context import Context
from av_plugin_sdk.errors import NotFound, Unsupported
from av_plugin_sdk.testing import SourceConformance
from av_plugin_sdk.types import Scope
from golden_case import Golden

PNG = b"\x89PNG-picture"


class Items:
    def __init__(self, steps, *columns):
        self._items = (steps, list(columns))

    def items_list(self):
        return self._items


class Sequence:
    def __init__(self, name, context, steps, values):
        self.name, self.context = name, types.SimpleNamespace(to_dict=lambda: context)
        self.data = Items(steps, values, [None] * len(steps), [1_700_000_000.0] * len(steps))


class Blob:
    def load(self):
        return PNG


class Run:
    def __init__(self, identifier, repo=None, read_only=False):
        assert read_only
        self.hash, full = identifier, identifier == "r1"
        self.name, self.experiment = ("first", "vision") if full else (f"Run: {identifier}", None)
        self.creation_time, self.end_time = (1_700_000_000.0, 1_700_000_100.0) if full else (1_700_000_200.0, None)
        self.active, self.tags, self.full, self.artifacts_uri = not full, ["baseline"] if full else [], full, None

    def __getitem__(self, key):
        if not self.full:
            raise KeyError("No key () is present.")
        return {"hparams": {"lr": 0.001}}

    def metrics(self):
        if not self.full:
            return [Sequence("bad", {}, [0], [math.nan])]
        return [Sequence("loss", {"subset": "val"}, [0, 1], [2.0, 1.0]), Sequence("loss", {}, [0], [3.0])]

    def collect_sequence_info(self, sequence_types, skip_last_value):
        if not self.full:
            return {}
        return {"texts": [{"name": "note", "context": {}}], "images": [{"name": "a pic", "context": {"k": 1}}],
                "audios": [], "figures": [{"name": "fig", "context": {}}]}

    def get_text_sequence(self, name, context):
        return types.SimpleNamespace(data=Items([0], [types.SimpleNamespace(data="hello")]))

    def get_image_sequence(self, name, context):
        image = types.SimpleNamespace(format="PNG", storage={"data": Blob()})
        return types.SimpleNamespace(data=Items([3, 3], [image, image]))

    def get_terminal_logs(self):
        if not self.full:
            return None
        return types.SimpleNamespace(values=types.SimpleNamespace(values_list=lambda: [types.SimpleNamespace(data="step 1")]))


class Repo:
    closed = 0

    def __init__(self, path):
        assert (Path(path) / ".aim" / "VERSION").is_file()

    def _recreate_index(self):
        pass

    def list_all_runs(self):
        return ["r2", "r1"]

    def close(self):
        Repo.closed += 1


@pytest.fixture
def library(monkeypatch):
    package, storage, context = (types.ModuleType(n) for n in ("aim", "aim.storage", "aim.storage.context"))
    package.Repo, package.Run, context.Context = Repo, Run, dict
    for name, module in (("aim", package), ("aim.storage", storage), ("aim.storage.context", context)):
        monkeypatch.setitem(sys.modules, name, module)


@pytest.fixture
def repository(tmp_path):
    (tmp_path / "project" / ".aim").mkdir(parents=True)
    (tmp_path / "project" / ".aim" / "VERSION").write_text("3.29", encoding="utf-8")
    return tmp_path / "project"


class TestConformance(Golden, SourceConformance):
    @pytest.fixture(autouse=True)
    def _sample(self, library, repository):
        self.where = str(repository)

    def make_source(self, ctx):
        return AimSource(ctx)

    def location(self):
        return self.where


def test_runs_with_their_series_and_files(library, repository, tmp_path):
    source = AimSource(Context(temporary=tmp_path / "work"))
    seen = source.inspect(str(repository / ".aim"), Scope())
    assert seen.runs == 2 and [w.code for w in seen.warnings] == ["not-copied"]
    first, second = source.runs(Scope())
    assert (first.id, first.name, first.experiment, first.status) == ("r1", "first", "vision", "finished")
    assert second.name == "" and second.status == "running" and second.params == {} and second.metrics == ()
    assert second.extra["unplotted"] == {"bad": 1} and second.artifacts == ()
    assert first.params == {"hparams": {"lr": 0.001}} and first.tags == {"baseline": "true"}
    assert [m.name for m in first.metrics] == ["loss", "loss/subset=val"]
    assert first.metrics[1].points[0].time.startswith("2023-11-14")
    files = {i.path: i for i in first.artifacts}
    assert set(files) == {"r1/texts/note.jsonl", "r1/images/a_pic.k=1/3.png", "r1/images/a_pic.k=1/3.png.2",
                          "r1/terminal.log"}
    assert json.loads(source.open(files["r1/texts/note.jsonl"]).read()) == {"step": 0, "text": "hello"}
    assert source.open(files["r1/images/a_pic.k=1/3.png"]).read() == PNG
    assert source.open(files["r1/terminal.log"], 5).read() == b"1\n"
    closed = Repo.closed
    source.close()
    source.close()
    assert Repo.closed == closed + 1 and not (tmp_path / "work" / "aim").exists()
    assert sorted(p.name for p in repository.rglob("*")) == [".aim", "VERSION"]


def test_what_is_refused(repository, tmp_path, monkeypatch):
    assert adapters.create("aim").detect(str(tmp_path)) is None
    assert adapters.create("aim").detect(str(repository)).platform == "aim"
    with pytest.raises(NotFound, match="holds no Aim"):
        AimSource().inspect(str(tmp_path), Scope())
    monkeypatch.setitem(sys.modules, "aim", None)
    with pytest.raises(Unsupported, match="needs the .aim. package"):
        AimSource().inspect(str(repository), Scope())


def test_a_repository_aim_wrote():
    where = os.environ.get("AV_TEST_AIM")
    if not where:
        pytest.skip("AV_TEST_AIM is not set")
    before = {p: p.read_bytes() for p in Path(where).rglob("*") if p.is_file()}
    source = AimSource()
    try:
        source.inspect(where, Scope())
        runs = {r.name or "plain": r for r in source.runs(Scope())}
        first = runs["first"]
        assert first.experiment == "vision" and first.tags == {"baseline": "true"} and first.status == "finished"
        assert first.params["hparams"] == {"lr": 0.001, "layers": [1, 2]}
        loss = {m.name: [(p.step, round(p.value, 3)) for p in m.points] for m in first.metrics}
        assert loss["loss/subset=train"] == [(0, 1.0), (1, 0.5), (2, 0.333), (3, 0.25), (4, 0.2)]
        assert [v for _, v in loss["loss/subset=val"]] == [2.0, 1.0, 0.667, 0.5, 0.4]
        files = {i.path.split("/", 1)[1]: i for i in first.artifacts}
        assert json.loads(source.open(files["texts/note.jsonl"]).read()) == {"step": 0, "text": "hello"}
        assert source.open(files["images/pic/0.png"]).read().startswith(b"\x89PNG")
        assert runs["plain"].extra["unplotted"] == {"bad": 1}
    finally:
        source.close()
    assert {p: p.read_bytes() for p in Path(where).rglob("*") if p.is_file()} == before
