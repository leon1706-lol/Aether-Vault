"""W&B: run files written the way `wandb` writes them (a real one when AV_TEST_WANDB_PYTHON names an interpreter that
has `wandb`), and the service through an object shaped like `wandb.Api`."""
import base64
import hashlib
import io
import json
import os
import struct
import subprocess
import sys
import zlib
from types import SimpleNamespace

import pytest

from av_integrations import adapters
from av_integrations.adapters import weights
from av_integrations.adapters.weights import WandbSource, log_records
from av_plugin_sdk.context import Connection, Context
from av_plugin_sdk.errors import Damaged, NotFound, Unsupported
from av_plugin_sdk.testing import SourceConformance
from av_plugin_sdk.types import FileItem, Scope
from golden_case import Golden


def varint(value):
    out = bytearray()
    while True:
        out.append((value & 0x7F) | (0x80 if value > 0x7F else 0))
        value >>= 7
        if not value:
            return bytes(out)


def field(number, value):
    if isinstance(value, int):
        return varint(number << 3) + varint(value)
    data = value.encode() if isinstance(value, str) else value
    return varint(number << 3 | 2) + varint(len(data)) + data


def item(key, value, nested=False):
    return (field(2, key) if nested else field(1, key)) + field(16, json.dumps(value))


def log(records, block=32768):
    """A LevelDB log: records split over 32 KiB blocks."""
    out = bytearray(b":W&B\xe1\xbe\x00")
    for data in records:
        first = True
        while True:
            left = block - len(out) % block
            if left < 7:
                out += b"\0" * left
                continue
            part, data = data[:left - 7], data[left - 7:]
            kind = (1 if not data else 2) if first else (4 if not data else 3)
            out += struct.pack("<IHB", zlib.crc32(part, zlib.crc32(bytes([kind]))), len(part), kind) + part
            first = False
            if not data:
                break
    return bytes(out)


def run_records(exit_code=0):
    config = field(1, item("lr", 0.1)) + field(1, item("_wandb", {})) + field(1, item("deep", {"value": 3, "desc": None}))
    run = (field(1, "abc") + field(3, "demo") + field(4, config) + field(6, "g") + field(7, "train")
           + field(8, "first") + field(9, "n") + field(10, "a") + field(17, field(1, 1700000000))
           + field(21, field(1, "url") + field(2, "c" * 40)))
    records = [field(17, run), field(5, field(1, item("late", "x" * 70000)))]
    for step, loss in enumerate((1.0, 0.5, float("nan"))):
        row = field(1, item("loss", loss, nested=True)) + field(1, item("_step", step, nested=True))
        row += field(1, item("_timestamp", 1700000000.5 + step, nested=True)) + field(1, item("txt", "hi", nested=True))
        records.append(field(2, row + field(2, field(1, step))))
    records.append(field(2, field(1, item("acc", 1)) + field(2, field(1, 7))))
    records.append(field(3, field(1, item("best", 0.5)) + field(1, field(1, "raw") + field(16, "not json{"))))
    if exit_code is not None:
        records.append(field(18, field(1, exit_code)))
    return records


def offline(root, name="offline-run-1-abc", records=None, data=None):
    folder = root / "wandb" / name
    (folder / "files").mkdir(parents=True)
    (folder / "files" / "model.bin").write_bytes(b"weights")
    (folder / f"run-{name.rsplit('-', 1)[1]}.wandb").write_bytes(data or log(records or run_records()))
    return folder


@pytest.fixture
def project(tmp_path):
    offline(tmp_path)
    offline(tmp_path, "run-2-def", [field(17, field(1, "def"))])
    (tmp_path / "wandb" / "latest-run").mkdir()
    return tmp_path


class TestConformance(Golden, SourceConformance):
    @pytest.fixture(autouse=True)
    def _sample(self, project):
        self.where = str(project)

    def make_source(self, ctx):
        return WandbSource(ctx)

    def location(self):
        return self.where


def opened(location, scope=Scope(), ctx=None):
    source = WandbSource(ctx) if ctx else WandbSource()
    return source, source.inspect(str(location), scope)


def test_offline_runs(project):
    source, seen = opened(project)
    assert seen.runs == 2 and seen.details["experiments"] == ["", "demo"]
    first, second = source.runs(Scope())
    assert first.id == "abc" and first.name == "first" and first.experiment == "demo" and first.status == "finished"
    assert first.params["lr"] == 0.1 and first.params["deep"] == 3 and "_wandb" not in first.params
    assert first.tags == {"a": "", "group": "g", "job_type": "train"} and first.commit == "c" * 40
    metrics = {s.name: s for s in first.metrics}
    assert [p.value for p in metrics["loss"].points] == [1.0, 0.5] and metrics["acc"].points[0].step == 7
    assert first.extra["not_finite"] == {"loss": 1, "txt": 3} and first.extra["notes"] == "n"
    assert first.extra["summary"] == {"best": 0.5, "raw": "not json{"}
    assert second.status == "unfinished" and second.name == "def" and second.started == ""
    files = {i.path: i for i in first.artifacts}
    assert set(files) == {"files/model.bin", "run-abc.wandb"}
    assert source.open(files["files/model.bin"], 2).read() == b"ights"
    assert [r.id for r in source.runs(Scope(select=("first",)))] == ["abc"]
    assert [r.id for r in source.runs(Scope(since="2030-01-01"))] == ["def"]
    assert [r.id for r in source.runs(Scope(), after="abc")] == ["def"]
    with pytest.raises(NotFound):
        source.open(FileItem("x", 1, key="file:../../x"))
    assert opened(project / "wandb")[1].runs == 2


def test_a_failed_and_a_cut_off_run(tmp_path):
    whole = log(run_records(exit_code=1))
    offline(tmp_path / "a", data=whole)
    assert next(opened(tmp_path / "a")[0].runs(Scope())).status == "failed"
    offline(tmp_path / "b", data=whole[:-3])
    assert next(opened(tmp_path / "b")[0].runs(Scope())).status == "unfinished"
    offline(tmp_path / "c", data=whole + b"\x01\x02")
    assert opened(tmp_path / "c")[1].runs == 1


def test_records_over_blocks():
    records = [b"a" * 100, b"b" * 70000, b"c"]
    assert list(log_records(io.BytesIO(log(records)), "x")) == records
    padded = [b"a" * (32768 - 7 - 7 - 3), b"z"]
    assert list(log_records(io.BytesIO(log(padded)), "x")) == padded


@pytest.mark.parametrize("data,needle", [
    (b"nothing here", "not a W&B run file"), (b"", "not a W&B run file"),
    (b":W&B\xe1\xbe\x00" + struct.pack("<IHB", 1, 1, 1) + b"x", "damaged")])
def test_damaged_files(data, needle):
    with pytest.raises(Damaged, match=needle):
        list(log_records(io.BytesIO(data), "x"))


@pytest.mark.parametrize("record", [b"\x88\x01\x01", field(2, field(1, field(1, "_step") + field(16, '"x"')) + field(1, item("a", 1))), b"\x0a"])
def test_damaged_records(record):
    with pytest.raises(Damaged):
        weights.OfflineRun().add(record)


def test_a_record_too_large(monkeypatch):
    monkeypatch.setattr(weights, "_MAX_RECORD", 10)
    with pytest.raises(Damaged, match="too large"):
        list(log_records(io.BytesIO(log([b"a" * 20])), "x"))


class File(SimpleNamespace):
    pass


def service(secret="key", files=None):
    md5 = base64.b64encode(hashlib.md5(b"bytes").digest()).decode()
    listed = files or [File(name="model.bin", size=5, md5=md5, url="http://files.invalid/model.bin"),
                       File(name="plain.txt", size=5, md5="???", url="http://files.invalid/plain.txt")]
    artifact = SimpleNamespace(name="model:v3", type="model", aliases=["latest"],
                               files=lambda: [File(name="w.pt", size=5, md5=None, url="http://files.invalid/w.pt")])

    def run(number, **extra):
        values = dict(id=f"r{number}", name=f"run {number}", state="finished", created_at=f"2026-01-0{number}T00:00:00Z",
                      config={"lr": {"value": 1, "desc": None}, "_wandb": 1}, summary={"loss": 0.1, "_step": 2},
                      tags=["t"], metadata={"git": {"commit": "d" * 40}}, group="g", job_type="", notes="",
                      files=lambda: listed, logged_artifacts=lambda: [artifact],
                      scan_history=lambda: [{"_step": 0, "_timestamp": 1700000000, "loss": 1.0, "gone": None},
                                            {"_step": 1, "loss": 0.1}])
        values.update(extra)
        return SimpleNamespace(**values)

    class Api:
        def runs(self, path):
            assert path == "me/demo"
            return [run(2, metadata=None, created_at="2026-01-02T00:00:00Z"), run(1)]

    class Client:
        def request(self, method, path, **kwargs):
            return SimpleNamespace(status_code=200, raw=io.BytesIO(b"bytes"))

    ctx = Context(connection=Connection("w", "wandb", "", secret), http=Client())
    source = WandbSource(ctx)
    source.api = Api()
    return source


def test_the_service():
    source = service()
    seen = source.inspect("wandb://me/demo", Scope())
    assert seen.runs == 2 and [w.code for w in seen.warnings] == ["service"]
    first, second = source.runs(Scope())
    assert (first.id, second.id) == ("r1", "r2") and first.params == {"lr": 1} and first.commit == "d" * 40
    assert second.commit == "" and first.extra["summary"] == {"loss": 0.1}
    assert first.extra["artifact_versions"] == [{"name": "model:v3", "type": "model", "aliases": ["latest"]}]
    files = {i.path: i for i in first.artifacts}
    assert set(files) == {"files/model.bin", "files/plain.txt", "artifacts/model-v3/w.pt"}
    assert files["files/model.bin"].hashes == {"md5": hashlib.md5(b"bytes").hexdigest()} and files["files/plain.txt"].hashes == {}
    assert source.open(files["files/model.bin"], 1).read() == b"ytes"
    with pytest.raises(Damaged, match="not a usable name"):
        service(files=[File(name="../x", size=1, md5="", url="u")]).inspect("wandb://me/demo", Scope())


def test_the_client_it_builds():
    source = WandbSource(Context(connection=Connection("w", "wandb", "", "key", {"allow_private": "true"})))
    with pytest.raises(Unsupported):
        source.open(FileItem("x", 1, key="url:ftp://nowhere/x"))
    assert source._http.headers["Authorization"].startswith("Basic ")
    bare = WandbSource()
    with pytest.raises(Exception):
        bare.open(FileItem("x", 1, key="url:ftp://nowhere/x"))
    assert "Authorization" not in bare._http.headers


def test_without_the_package(monkeypatch):
    monkeypatch.setitem(sys.modules, "wandb", None)
    with pytest.raises(Unsupported, match="migrate-wandb"):
        WandbSource().inspect("wandb://me/demo", Scope())


def test_the_api_gets_the_sign_in(monkeypatch):
    seen = {}
    monkeypatch.setitem(sys.modules, "wandb", SimpleNamespace(Api=lambda **kwargs: seen.update(kwargs) or "api"))
    ctx = Context(connection=Connection("w", "wandb", "http://my.wandb", "key"))
    assert WandbSource(ctx)._api() == "api"
    assert seen == {"api_key": "key", "overrides": {"base_url": "http://my.wandb"}}


def test_detection(project, tmp_path):
    source = adapters.create("wandb")
    assert source.detect("wandb://me/demo").needs_auth and source.detect(str(project)).platform == "wandb"
    assert source.detect(str(tmp_path / "none")) is None
    with pytest.raises(NotFound, match="no W&B run folders"):
        source.inspect(str(tmp_path / "none"), Scope())


def test_a_run_written_by_wandb(tmp_path):
    python = os.environ.get("AV_TEST_WANDB_PYTHON")
    if not python:
        pytest.skip("AV_TEST_WANDB_PYTHON is not set")
    script = ("import wandb\n"
              "r = wandb.init(project='demo', mode='offline', config={'lr': 0.001}, tags=['a'], name='first')\n"
              "for i in range(400):\n    r.log({'loss': 1.0 / (i + 1), 'note': 'x' * 200}, step=i)\n"
              "open('model.bin', 'wb').write(b'weights')\nr.save('model.bin')\nr.finish()\n")
    env = {**os.environ, "WANDB_SILENT": "true", "PYTHONPATH": ""}
    subprocess.run([python, "-c", script], cwd=tmp_path, env=env, check=True, timeout=300)
    source, seen = opened(tmp_path)
    [run] = source.runs(Scope())
    assert run.name == "first" and run.status == "finished" and run.params["lr"] == 0.001 and "a" in run.tags
    [loss] = [s for s in run.metrics if s.name == "loss"]
    assert [p.step for p in loss.points] == list(range(400)) and loss.points[-1].value == 1.0 / 400
    files = {i.path: i for i in run.artifacts}
    assert source.open(files["files/model.bin"]).read() == b"weights" and seen.runs == 1


def test_before_opening_and_small_cases(tmp_path, monkeypatch):
    with pytest.raises(NotFound, match="was opened"):
        list(WandbSource().runs(Scope()))
    assert list(WandbSource().files("x")) == [] and list(WandbSource().revisions(Scope())) == []
    folder = offline(tmp_path)
    (folder / "files" / "sub").mkdir()
    assert len(next(opened(tmp_path)[0].runs(Scope())).artifacts) == 2
    monkeypatch.setitem(sys.modules, "wandb", SimpleNamespace(Api=lambda **kwargs: kwargs))
    assert WandbSource(Context(connection=Connection("w", "wandb", "", "key")))._api() == {"api_key": "key"}
    source = service()
    source._http = None
    source.context = Context(connection=Connection("w", "wandb", "", ""))
    for _ in range(2):
        with pytest.raises(Unsupported):
            source.open(FileItem("x", 1, key="url:ftp://nowhere/x"))


def test_a_linked_run_file_is_not_read(project, monkeypatch):
    monkeypatch.setattr(weights.Path, "is_symlink", lambda path: path.suffix == ".wandb")
    assert [r.status for r in opened(project)[0].runs(Scope())] == ["unfinished", "unfinished"]


def test_sweeps_and_reports_are_kept():
    class Swept:
        sweep_name = "s1"
        sweep = SimpleNamespace(name="search", config={"method": "grid"})

    class Gone:
        sweep_name = "s2"

        @property
        def sweep(self):
            raise ValueError("deleted")

    source = service()
    listed = source.api.runs
    source.api.runs = lambda path: [SimpleNamespace(**vars(run), sweep_name="s1", sweep=Swept.sweep) for run in listed(path)]
    source.api.reports = lambda path: [SimpleNamespace(display_name="Results", description=None, url="http://r.invalid/1")]
    source.inspect("wandb://me/demo", Scope())
    first, second = source.runs(Scope())
    assert first.extra["sweep"] == {"id": "s1", "name": "search", "config": {"method": "grid"}}
    assert first.extra["project_reports"] == [{"display_name": "Results", "description": "", "url": "http://r.invalid/1"}]
    assert "project_reports" not in second.extra
    assert source._sweep(Gone()) == {"id": "s2"} and source._sweep(Swept()) ["name"] == "search"
