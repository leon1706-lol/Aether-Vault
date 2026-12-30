"""Stores written by the real `mlflow`: a file store, a SQLite store and a running tracking server."""
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest
import requests

from av_integrations import adapters
from av_integrations.adapters import mlflow as module
from av_integrations.adapters.mlflow import MlflowSource
from av_plugin_sdk.context import Connection, Context
from av_plugin_sdk.errors import Damaged, NotFound, Unsupported
from av_plugin_sdk.testing import SourceConformance
from av_plugin_sdk.types import FileItem, Scope
from golden_case import Golden

pytest.importorskip("mlflow")
pytest.importorskip("yaml")

MAKE = """
import os, sys, mlflow
mlflow.set_tracking_uri(sys.argv[1])
exp = mlflow.create_experiment("exp one", artifact_location=sys.argv[2] or None)
with mlflow.start_run(experiment_id=exp, run_name="parent") as p:
    mlflow.log_param("lr", 0.1)
    mlflow.log_metric("train/loss", 1.0, step=0)
    mlflow.log_metric("train/loss", 0.5, step=1)
    mlflow.log_text("hello", "notes/a.txt")
    mlflow.set_tag("mlflow.source.git.commit", "c" * 40)
    with mlflow.start_run(experiment_id=exp, run_name="child", nested=True):
        mlflow.log_metric("bad", float("nan"))
        mlflow.log_metric("bad", 2.0, step=1)
client = mlflow.tracking.MlflowClient()
client.create_registered_model("m")
client.create_model_version("m", p.info.artifact_uri + "/notes", p.info.run_id)
client.set_registered_model_alias("m", "champion", "1")
with mlflow.start_run(experiment_id=exp, run_name="gone") as g:
    pass
client.delete_run(g.info.run_id)
"""


def make(folder, uri, artifacts=""):
    env = {**os.environ, "MLFLOW_ALLOW_FILE_STORE": "true", "MLFLOW_DISABLE_AGENT_HINT": "1", "PYTHONUTF8": "1"}
    done = subprocess.run([sys.executable, "-c", MAKE, uri, artifacts], cwd=folder, env=env, capture_output=True, encoding="utf-8",
                          errors="replace")
    assert done.returncode == 0, done.stderr[-2000:]


@pytest.fixture(scope="module")
def stores(tmp_path_factory):
    base = tmp_path_factory.mktemp("mlflow")
    (base / "files").mkdir()
    (base / "sqlite").mkdir()
    make(base / "files", "file:./mlruns")
    make(base / "sqlite", "sqlite:///mlflow.db", (base / "sqlite" / "artifacts").as_uri())
    return base


@pytest.fixture(params=["files", "sqlite"])
def location(request, stores, tmp_path):
    """A copy elsewhere: the addresses inside still name the old place."""
    root = tmp_path / request.param
    shutil.copytree(stores / request.param, root)
    return str(root / "mlruns") if request.param == "files" else str(root / "mlflow.db")


class TestConformance(Golden, SourceConformance):
    @pytest.fixture(autouse=True)
    def _sample(self, location):
        self.where = location

    def make_source(self, context):
        return MlflowSource(context)

    def location(self):
        return self.where


def source(where, context=None):
    found = MlflowSource(context) if context else MlflowSource()
    found.inspect(where, Scope())
    return found


def check_runs(found):
    runs = {run.name: run for run in found.runs(Scope())}
    assert set(runs) == {"parent", "child"}
    parent, child = runs["parent"], runs["child"]
    assert parent.experiment == "exp one" and parent.status == "finished" and parent.params == {"lr": "0.1"}
    loss = next(m for m in parent.metrics if m.name == "train/loss")
    assert [(p.step, p.value) for p in loss.points] == [(0, 1.0), (1, 0.5)] and loss.points[0].time
    assert child.parent == parent.id and parent.commit == "c" * 40
    assert child.extra["not_finite"] == {"bad": 1} and [p.value for p in child.metrics[0].points] == [2.0]
    assert parent.extra["model_versions"] == [{"name": "m", "version": "1", "aliases": ["champion"]}]
    [artifact] = parent.artifacts
    assert artifact.path == "notes/a.txt"
    with found.open(artifact, 1) as data:
        assert data.read() == b"ello"
    ordered = [run.id for run in found.runs(Scope())]
    assert [run.id for run in found.runs(Scope(), after=ordered[0])] == ordered[1:]
    assert list(found.runs(Scope(select=("other",)))) == []


def test_runs_from_a_store_that_was_moved(stores, tmp_path):
    for kind, name in (("files", "mlruns"), ("sqlite", "mlflow.db")):
        root = tmp_path / kind
        shutil.copytree(stores / kind, root)
        if kind == "sqlite":
            database = sqlite3.connect(root / name)
            database.execute("UPDATE runs SET artifact_uri = replace(artifact_uri, ?, ?)",
                             ((stores / kind).as_uri(), root.as_uri()))
            database.commit()
            database.close()
        found = source(str(root / name if kind == "sqlite" else root))
        check_runs(found)
        seen = found.inspect(str(root / name), Scope())
        assert seen.runs == 2 and seen.files == 1 and seen.details["model_versions"] == 1 and seen.warnings == ()


def test_an_address_outside_the_store_is_not_read(stores, tmp_path):
    root = tmp_path / "s"
    shutil.copytree(stores / "sqlite", root)
    secret = tmp_path / "secret"
    secret.mkdir()
    (secret / "key.txt").write_text("private", encoding="utf-8")
    shutil.rmtree(root / "artifacts")
    database = sqlite3.connect(root / "mlflow.db")
    database.execute("UPDATE runs SET artifact_uri = ?", (secret.as_uri(),))
    database.commit()
    database.close()
    found = source(str(root / "mlflow.db"))
    seen = found.inspect(str(root / "mlflow.db"), Scope())
    assert seen.files == 0 and {w.code for w in seen.warnings} == {"artifacts-missing"}
    with pytest.raises(NotFound):
        found.open(FileItem("key.txt", 7, key=f"file:{secret / 'key.txt'}"))
    with pytest.raises(Unsupported):
        found.open(FileItem("x", 1, key="server:run:x"))


def test_what_is_and_is_not_a_store(tmp_path):
    assert MlflowSource().detect(str(tmp_path)) is None
    (tmp_path / "junk.db").write_bytes(b"not a database at all")
    assert MlflowSource().detect(str(tmp_path / "junk.db")) is None
    other = sqlite3.connect(tmp_path / "other.db")
    other.execute("CREATE TABLE t (a)")
    other.commit()
    other.close()
    assert MlflowSource().detect(str(tmp_path / "other.db")) is None
    (tmp_path / "bad.db").write_bytes(b"SQLite format 3\0" + b"\xff" * 200)
    with pytest.raises(Damaged):
        MlflowSource().detect(str(tmp_path / "bad.db"))
    with pytest.raises(NotFound):
        MlflowSource().inspect(str(tmp_path), Scope())
    server = MlflowSource().detect("mlflow+http://example.invalid")
    assert server.needs_auth and adapters.create("mlflow").detect("http://example.invalid") is None
    assert module._local_path("file://server/share") is None and module._local_path("s3://b/k") is None
    assert module._local_path("plain/path") == Path("plain/path")
    assert module._local_path("file:///C:/runs") == Path("C:/runs")  # a drive letter, on every system


def test_damaged_file_store_values(stores, tmp_path):
    root = tmp_path / "f"
    shutil.copytree(stores / "files", root)
    metric = next(root.glob("mlruns/*/*/metrics/train/loss"))
    metric.write_text("nonsense\n", encoding="utf-8")
    with pytest.raises(Damaged, match="cannot be read"):
        list(source(str(root)).runs(Scope()))
    experiment = next(p for p in (root / "mlruns").iterdir() if p.name.isdigit() and p.name != "0")
    meta = experiment / "meta.yaml"
    meta.write_text(meta.read_text(encoding="utf-8").replace("active", "deleted"), encoding="utf-8")
    (experiment.parent / "junk").mkdir()
    assert [e["name"] for e in source(str(root)).store.experiments()] == ["Default"]


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    folder = tmp_path_factory.mktemp("server")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    env = {**os.environ, "MLFLOW_DISABLE_AGENT_HINT": "1", "PYTHONUTF8": "1"}
    log = open(folder / "server.log", "wb")
    process = subprocess.Popen(
        [sys.executable, "-m", "mlflow", "server", "--backend-store-uri", "sqlite:///server.db", "--artifacts-destination",
         (folder / "artifacts").as_uri(), "--host", "127.0.0.1", "--port", str(port), "--workers", "1"],
        cwd=folder, env=env, stdout=log, stderr=subprocess.STDOUT)
    url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(240):
            try:
                if requests.get(url + "/health", timeout=2).ok:
                    break
            except requests.RequestException:
                time.sleep(0.5)
            assert process.poll() is None, (folder / "server.log").read_text(errors="replace")[-2000:]
        make(folder, url)
        yield url
    finally:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True)
        else:
            process.terminate()
        process.wait(timeout=60)
        log.close()


def test_runs_from_a_running_server(server):
    context = Context(connection=Connection("c", "mlflow", server, "token", {"allow_private": "true"}))
    found = source("mlflow+" + server, context)
    check_runs(found)
    seen = found.inspect("mlflow+" + server, Scope())
    assert seen.runs == 2 and seen.files == 1 and "exp one" in seen.details["experiments"]
    assert seen.version.startswith("3.")
    assert found.detect("mlflow+" + server).platform == "mlflow"


class Answer:
    def __init__(self, body=None, data=b"", status=200):
        import io as _io

        self.body, self.status_code, self.raw = body, status, _io.BytesIO(data)

    def json(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None


class Scripted:
    """A server that pages, repeats itself and ignores `Range`."""

    def __init__(self, pages=(), calls=()):
        self.pages, self.calls, self.sent = list(pages), list(calls), []

    def request(self, method, path, **kwargs):
        self.sent.append((path, kwargs))
        return self.pages.pop(0) if self.pages else Answer(data=b"abcdef")

    def json(self, path, params=None):
        self.sent.append((path, params))
        return self.calls.pop(0)


def test_a_server_that_pages_loops_or_ignores_a_range():
    experiments = [Answer({"experiments": [{"experiment_id": 2, "name": "b"}], "next_page_token": "t"}),
                   Answer({"experiments": [{"experiment_id": 1, "name": "a"}]})]
    assert [e["name"] for e in module._Server(Scripted(experiments)).experiments()] == ["a", "b"]
    loop = [Answer({"next_page_token": "t"}), Answer({"next_page_token": "t"})]
    with pytest.raises(Damaged, match="never end"):
        module._Server(Scripted(loop)).experiments()

    point = {"step": 0, "value": 1, "timestamp": 1}
    store = module._Server(Scripted(calls=[{"metrics": [point], "next_page_token": "n"}, {"metrics": [point]}]))
    assert len(store.metrics({"run_id": "r", "latest": ["k"]})["k"]) == 2
    store = module._Server(Scripted(calls=[{"next_page_token": "n"}, {"next_page_token": "n"}]))
    with pytest.raises(Damaged, match="never end"):
        store.metrics({"run_id": "r", "latest": ["k"]})

    listing = [{"files": [{"path": "../x"}, {"path": "d", "is_dir": True}, {"path": "f", "file_size": "3"}]},
               {"files": [{"path": "d"}, {"path": "d/g"}]}]
    found = list(module._Server(Scripted(calls=listing)).artifacts({"run_id": "r"}))
    assert [(i.path, i.size) for i in found] == [("f", 3), ("d/g", 0)]

    assert module._Server(Scripted()).open("server:r:f", 2).read() == b"cdef"
    assert module._Server(Scripted([Answer(data=b"cdef", status=206)])).open("server:r:f", 2).read() == b"cdef"
    assert module._Server(Scripted()).open("server:r:f", 99).read() == b""

    one = {"name": "m", "version": 1, "run_id": "r"}
    store = module._Server(Scripted(calls=[{"model_versions": [one], "next_page_token": "n"}, {"model_versions": []},
                                           {"registered_model": {}}]))
    assert store.versions() == [{"name": "m", "version": "1", "run_id": "r", "aliases": []}]


def test_a_remote_artifact_address_is_reported(stores, tmp_path):
    root = tmp_path / "s"
    shutil.copytree(stores / "sqlite", root)
    database = sqlite3.connect(root / "mlflow.db")
    database.execute("UPDATE runs SET artifact_uri = 's3://bucket/path'")
    database.commit()
    database.close()
    shutil.rmtree(root / "artifacts")
    assert {w.code for w in source(str(root / "mlflow.db")).inspect(str(root / "mlflow.db"), Scope()).warnings} == {"artifacts-missing"}


def test_a_folder_that_is_not_there_is_not_a_source(tmp_path):
    with pytest.raises(NotFound, match="not an MLflow"):
        MlflowSource().inspect(str(tmp_path / "nothing"), Scope())


def test_runs_have_no_revisions_and_so_no_revision_files(stores):
    found = source(str(stores / "files"))
    assert list(found.revisions(Scope())) == [] and list(found.files("x")) == []


def test_a_server_whose_pages_or_folders_go_round_is_refused():
    from av_integrations.adapters.mlflow import _Server

    class Answers:
        def __init__(self, answer):
            self.answer, self.calls = answer, 0

        def json(self, path, params=None):
            self.calls += 1
            assert self.calls < 20, "the loop was not stopped"
            return self.answer(path, params or {})

    turns = {"": "a", "a": "b", "b": "a"}
    server = _Server(Answers(lambda path, p: {"next_page_token": turns[p.get("page_token", "")]}))
    with pytest.raises(Damaged, match="never end"):
        server.versions()
    other = {"": "d", "d": "d/e", "d/e": "d"}
    server = _Server(Answers(lambda path, p: {"files": [{"path": other[p.get("path", "")], "is_dir": True}]}))
    with pytest.raises(Damaged, match="contain each other"):
        list(server.artifacts({"run_id": "r"}))


LOGGED = """
import os, sys, mlflow
mlflow.set_tracking_uri(sys.argv[1])
exp = mlflow.create_experiment("models", artifact_location=sys.argv[2] or None)
class Model(mlflow.pyfunc.PythonModel):
    def predict(self, context, model_input, params=None):
        return model_input
with mlflow.start_run(experiment_id=exp) as run:
    info = mlflow.pyfunc.log_model(name="mm", python_model=Model(), params={"p": "1"})
    mlflow.log_metric("acc", 0.5, model_id=info.model_id)
mlflow.create_external_model(name="ext", experiment_id=exp)
"""


@pytest.mark.parametrize("kind", ["files", "sqlite"])
def test_the_files_of_a_logged_model_are_not_left_behind(tmp_path, kind):
    env = {**os.environ, "MLFLOW_ALLOW_FILE_STORE": "true", "MLFLOW_DISABLE_AGENT_HINT": "1", "PYTHONUTF8": "1"}
    uri, art = ("file:./mlruns", "") if kind == "files" else ("sqlite:///mlflow.db", (tmp_path / "old" / "a").as_uri())
    (tmp_path / "old").mkdir()
    done = subprocess.run([sys.executable, "-c", LOGGED, uri, art], cwd=tmp_path / "old", env=env, capture_output=True,
                          encoding="utf-8", errors="replace")
    assert done.returncode == 0, done.stderr[-2000:]
    shutil.move(tmp_path / "old", tmp_path / "new")
    source = MlflowSource(Context())
    source.inspect(str(tmp_path / "new" / ("mlruns" if kind == "files" else "mlflow.db")), Scope())
    records = {record.name: record for record in source.runs(Scope())}
    owner = next(r for r in records.values() if r.name != "ext")
    logged = owner.extra["logged_models"][0]
    assert logged["name"] == "mm" and logged["params"] == {"p": "1"} and logged["metrics"]["acc"][0][1] == 0.5
    model = next(i for i in owner.artifacts if i.path.endswith("/python_model.pkl"))
    assert model.path.startswith(f"logged-models/{logged['model_id']}/") and source.open(model).read(2)
    assert records["ext"].extra["logged_models"][0]["name"] == "ext" and records["ext"].artifacts
    after = [r.id for r in source.runs(Scope(), after=owner.id)]
    assert after == [records["ext"].id] and list(source.runs(Scope(), after=records["ext"].id)) == []


def test_logged_models_from_a_running_server(server, tmp_path):
    """Adds to the server's store, so it stands last."""
    env = {**os.environ, "MLFLOW_DISABLE_AGENT_HINT": "1", "PYTHONUTF8": "1"}
    done = subprocess.run([sys.executable, "-c", LOGGED, server, ""], cwd=tmp_path, env=env, capture_output=True,
                          encoding="utf-8", errors="replace")
    assert done.returncode == 0, done.stderr[-2000:]
    found = source("mlflow+" + server, Context(connection=Connection("c", "mlflow", server, "t", {"allow_private": "true"})))
    records = list(found.runs(Scope(select=("models",))))
    owner = next(r for r in records if r.name != "ext")
    assert owner.extra["logged_models"][0]["params"] == {"p": "1"}
    model = next(i for i in owner.artifacts if i.path.endswith("/python_model.pkl"))
    assert model.size == len(found.open(model).read()) > 0
    assert any(r.name == "ext" and r.artifacts for r in records)


def test_an_older_server_has_no_logged_models():
    class Old:
        def request(self, *args, **kwargs):
            raise NotFound("no such endpoint")

    assert module._Server(Old()).logged("1") == []


def test_logged_models_that_are_damaged_old_or_gone(tmp_path):
    experiment = tmp_path / "mlruns" / "1"
    for name, stage in (("m-kept", "active"), ("m-deleted", "deleted")):
        folder = experiment / "models" / name
        (folder / "metrics").mkdir(parents=True)
        (folder / "meta.yaml").write_text(f"model_id: {name}\nname: x\nlifecycle_stage: {stage}\nstatus: 2\n"
                                          "artifact_location: file:///nowhere/at/all/models/x/artifacts\n")
    (experiment / "meta.yaml").write_text("name: e\nlifecycle_stage: active\n")
    source = MlflowSource(Context())
    source.inspect(str(tmp_path / "mlruns"), Scope())
    record, = source.runs(Scope())
    assert record.id == "m-kept" and record.extra["artifacts_missing"] is True and record.artifacts == ()

    (experiment / "models" / "m-kept" / "metrics" / "acc").write_text("1 not-a-number 0\n")
    with pytest.raises(Damaged, match="metric acc"):
        list(source.runs(Scope()))
    (experiment / "models" / "m-kept" / "metrics" / "acc").write_text("1 nan 0\n")
    assert next(source.runs(Scope())).extra["logged_models"][0]["metrics"]["acc"] == [[0, "nan", 1]]
    (experiment / "models" / "m-kept" / "meta.yaml").write_text("model_id: ../../out\n")
    with pytest.raises(Damaged, match="plain id"):
        list(source.runs(Scope()))

    database = tmp_path / "two.db"
    with sqlite3.connect(database) as old:
        for table in ("experiments", "runs", "metrics"):
            old.execute(f"CREATE TABLE {table} (x)")
    assert module._Sqlite(database).logged("1") == []


def test_what_a_server_says_about_a_logged_model():
    class Page:
        def request(self, method, path, **more):
            return Answer({"models": [{"info": {"model_id": "m-1", "status": "LOGGED_MODEL_READY"},
                                       "data": {"metrics": [{"key": "acc", "value": 0.5, "step": 2, "timestamp": 3}]}}]})

        def json(self, path, **more):
            where = (more.get("params") or {}).get("artifact_directory_path")
            if where:
                return {"files": [{"path": "d", "is_dir": True}, {"path": "../x"}, {"path": "d/f", "file_size": 1}]}
            return {"files": [{"path": "d", "is_dir": True}]}

    server = module._Server(Page())
    found, = server.logged("1")
    assert found["status"] == "READY" and found["metrics"] == {"acc": [(2, 0.5, 3)]}
    assert [i.key for i in server.model_files(found)] == ["server:model/m-1:d/f"]
    assert server.model_missing(found) is False


def test_model_folders_that_contain_each_other_are_refused(monkeypatch):
    reader = module._Server(None)
    pages = {"": "a", "a": "a/b", "a/b": "a"}
    monkeypatch.setattr(reader, "_call", lambda what, **asked: {"files": [
        {"path": pages[asked.get("artifact_directory_path", "")], "is_dir": True}]})
    with pytest.raises(Damaged, match="contain each other"):
        list(reader.model_files({"model_id": "m-1"}))
