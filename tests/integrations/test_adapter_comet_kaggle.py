"""Comet and Kaggle against a local server answering in the shapes of their published APIs."""
import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest

from av_integrations import adapters
from av_integrations.adapters import releases
from av_integrations.adapters.comet import CometSource
from av_integrations.adapters.releases import KaggleSource
from av_plugin_sdk.context import Connection, Context
from av_plugin_sdk.errors import Damaged, NotFound
from av_plugin_sdk.testing import SourceConformance
from av_plugin_sdk.types import FileItem, Scope
from golden_case import Golden

DATA = b"0123456789" * 20


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        parts = urlsplit(self.path)
        query = {k: v[0] for k, v in parse_qs(parts.query).items()}
        self.server.seen.append((parts.path, query, self.headers.get("Authorization")))
        answer = self.server.answer(parts.path, query)
        if answer is None:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        data = answer if isinstance(answer, bytes) else json.dumps(answer).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def comet_answers(path, q):
    path = path.removeprefix("/api/rest/v2/")
    key = q.get("experimentKey")
    if path == "registry-model":
        return {"registryModels": [{"modelName": "clf"}]}
    if path == "registry-model/details":
        return {"versions": [{"version": "1.0.0", "experimentModel": {"experimentKey": "k1"}},
                             {"version": "2.0.0", "experimentModel": {"experimentKey": "k1"}}]}
    if path == "projects":
        return {"projects": [{"projectId": "p1", "projectName": "vision"}, {"projectId": "p2", "projectName": "audio"}]}
    if path == "experiments":
        if q["projectId"] == "p2":
            return {"experiments": [{"experimentKey": "k2", "experimentName": "a"}]}
        return {"experiments": [{"experimentKey": "k1", "experimentName": "first", "startTimeMillis": 1_700_000_000_000,
                                 "endTimeMillis": 1_700_000_100_000}]}
    if path == "experiment/metrics/summary":
        return {"values": [{"name": "loss"}, {"name": "note"}]} if key == "k1" else {"values": []}
    if path == "experiment/metrics/get-metric":
        if q["metricName"] == "note":
            return {"metrics": [{"metricValue": "high", "step": 1}]}
        return {"metrics": [{"metricValue": "0.5", "step": 1, "timestamp": 1_700_000_000_000}, {"metricValue": "0.25"}]}
    if path == "experiment/parameters":
        return {"values": [{"name": "lr", "valueCurrent": "0.001"}]}
    if path == "experiment/log-other":
        return {"values": []}
    if path == "experiment/tags":
        return {"tags": ["baseline"]}
    if path == "experiment/git/metadata":
        return {"parent": "abc123", "branch": "main", "origin": "https://example.org/r.git"} if key == "k1" else {}
    if path == "experiment/asset/list":
        if key != "k1":
            return {"assets": []}
        return {"assets": [{"fileName": "model.bin", "fileSize": len(DATA), "assetId": "a1"},
                           {"fileName": "img.png", "fileSize": len(DATA), "assetId": "a2"},
                           {"fileName": "img.png", "fileSize": len(DATA), "assetId": "a3"},
                           {"fileName": "big.tar", "fileSize": 9, "assetId": "a4", "remote": True, "link": "s3://b/big.tar"},
                           {"fileName": "../x", "fileSize": 1, "assetId": "a5"}]}
    if path == "experiment/asset/get-asset":
        return DATA
    return None


def kaggle_answers(path, q):
    path = path.removeprefix("/api/v1/")
    if path == "datasets/view/ann/birds":
        return {"title": "Birds", "licenseName": "CC0-1.0", "description": "pictures", "currentVersionNumber": 2,
                "versions": [{"versionNumber": 2, "creationDate": "2026-02-01T00:00:00Z", "versionNotes": "more",
                              "creatorName": "Ann"}, {"versionNumber": 1, "creationDate": "2026-01-01T00:00:00Z"}]}
    if path == "datasets/view/ann/old":
        return {"lastUpdated": "2025-01-01T00:00:00Z"}
    if path == "datasets/list/ann/old":
        return {"datasetFiles": [{"name": "x.csv", "totalBytes": len(DATA)}]}
    if path == "datasets/list/ann/birds":
        if q["datasetVersionNumber"] == "1":
            return {"datasetFiles": [{"name": "a b/one.csv", "totalBytes": len(DATA)}]}
        if "pageToken" in q:
            return {"datasetFiles": [{"name": "two.csv", "totalBytes": len(DATA)}]}
        return {"datasetFiles": [{"name": "one.csv", "totalBytes": len(DATA)}], "nextPageToken": "n"}
    if path == "datasets/list/ann/loop":
        return {"datasetFiles": [], "nextPageToken": "same"}
    if path == "datasets/view/ann/loop":
        return {}
    if path.startswith("datasets/download/"):
        return DATA
    base = "models/google/gemma/pytorch/2b"
    if path == f"{base}/get":
        return {"versionNumber": 3, "licenseName": "Gemma"}
    if path in (f"{base}/1/files", f"{base}/3/files"):
        return {"files": [{"name": "w.bin", "size": len(DATA), "creationDate": f"2026-0{path.split('/')[-2]}-01T00:00:00Z"}]}
    if path.startswith(f"{base}/") and "/download/" in path:
        return DATA
    return None


def serve(answer):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.answer, server.seen = answer, []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.fixture
def comet():
    server = serve(comet_answers)
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def kaggle():
    server = serve(kaggle_answers)
    yield server
    server.shutdown()
    server.server_close()


def context(server, secret="key", prefix=""):
    url = f"http://127.0.0.1:{server.server_address[1]}{prefix}"
    return Context(connection=Connection("c", "x", url, secret, {"allow_private": "true"}))


class TestComet(Golden, SourceConformance):
    @pytest.fixture(autouse=True)
    def _sample(self, comet):
        self.server = comet

    def make_source(self, ctx):
        return CometSource(context(self.server))

    def location(self):
        return "comet://team"


class TestKaggle(Golden, SourceConformance):
    @pytest.fixture(autouse=True)
    def _sample(self, kaggle):
        self.server = kaggle

    def make_source(self, ctx):
        return KaggleSource(context(self.server, prefix="/api/v1"))

    def location(self):
        return "kaggle://datasets/ann/birds"


def test_comet_experiments_become_runs(comet):
    source = CometSource(context(comet))
    seen = source.inspect("comet://team", Scope())
    assert seen.runs == 2 and seen.details["experiments"] == ["audio", "vision"]
    audio, run = source.runs(Scope())
    assert audio.status == "running" and audio.commit == "" and audio.metrics == ()
    assert run.name == "first" and run.status == "finished" and run.commit == "abc123" and run.started.startswith("2023-11")
    assert run.params == {"lr": "0.001"} and run.tags == {"baseline": "true", "registered_model:clf": "1.0.0,2.0.0"}
    [loss] = run.metrics
    assert [(p.step, p.value) for p in loss.points] == [(1, 0.25), (1, 0.5)] or [p.value for p in loss.points] == [0.5, 0.25]
    assert run.extra["unplotted"] == {"note": 1} and run.extra["git_branch"] == "main"
    files = {i.path: i for i in run.artifacts}
    assert set(files) == {"k1/model.bin", "k1/a2/img.png", "k1/a3/img.png", "k1/big.tar"}
    assert files["k1/big.tar"].reference == "s3://b/big.tar"
    assert source.open(files["k1/model.bin"], 3).read() == DATA[3:]
    with pytest.raises(NotFound, match="only referenced"):
        source.open(files["k1/big.tar"])
    assert all(authorization == "key" for _, _, authorization in comet.seen)
    assert any(w.code == "unsafe-name" for w in source.warnings)
    one = CometSource(context(comet))
    assert one.inspect("comet://team/audio", Scope()).runs == 1


def test_comet_refusals(comet):
    with pytest.raises(NotFound, match="not a Comet"):
        CometSource().inspect("x", Scope())
    with pytest.raises(NotFound, match="API key"):
        CometSource().inspect("comet://team", Scope())
    with pytest.raises(NotFound, match="not in team"):
        CometSource(context(comet)).inspect("comet://team/nope", Scope())
    assert adapters.create("comet").detect("https://www.comet.com/team/vision").needs_auth
    assert adapters.create("comet").detect("x") is None


def test_comet_too_many(comet, monkeypatch):
    monkeypatch.setattr("av_integrations.adapters.comet._MAX", 1)
    with pytest.raises(Damaged, match="more than 1"):
        CometSource(context(comet)).inspect("comet://team", Scope())


def test_kaggle_dataset_versions_and_models(kaggle):
    source = KaggleSource(context(kaggle, "ann:secret", "/api/v1"))
    seen = source.inspect("kaggle://datasets/ann/birds", Scope())
    assert seen.revisions == 2 and seen.files == 3
    first, second = source.revisions(Scope())
    assert (first.id, second.id) == ("version-1", "version-2") and second.message == "more" and second.author.name == "Ann"
    assert second.extra["licenseName"] == "CC0-1.0" and first.author is None
    [item] = source.files(first.id)
    assert item.path == "a b/one.csv" and source.open(item).read() == DATA
    assert kaggle.seen[-1][:2] == ("/api/v1/datasets/download/ann/birds/a%20b/one.csv", {"datasetVersionNumber": "1"})
    assert kaggle.seen[0][2] == "Basic " + base64.b64encode(b"ann:secret").decode()

    old = KaggleSource(context(kaggle, "token", "/api/v1"))
    assert old.inspect("https://www.kaggle.com/datasets/ann/old", Scope()).files == 1
    assert kaggle.seen[-1][2] == "Bearer token"

    model = KaggleSource(context(kaggle, "", "/api/v1"))
    seen = model.inspect("kaggle://models/google/gemma/pytorch/2b", Scope())
    assert seen.revisions == 2 and [w.code for w in seen.warnings] == ["version-missing"]
    one, three = model.revisions(Scope())
    assert three.time.startswith("2026-03") and three.extra["licenseName"] == "Gemma"
    [item] = model.files(one.id)
    assert model.open(item).read() == DATA and kaggle.seen[-1][0].endswith("/1/download/w.bin") and kaggle.seen[-1][2] is None


def test_kaggle_lists_that_never_end_or_are_too_long(kaggle, monkeypatch):
    with pytest.raises(Damaged, match="never ends"):
        KaggleSource(context(kaggle, "t", "/api/v1")).inspect("kaggle://datasets/ann/loop", Scope())
    monkeypatch.setattr(releases, "_MAX", 1)
    with pytest.raises(Damaged, match="more than 1"):
        KaggleSource(context(kaggle, "t", "/api/v1")).inspect("kaggle://datasets/ann/birds", Scope())


def test_kaggle_without_an_address(kaggle):
    assert KaggleSource().detect("https://www.kaggle.com/code/x") is None
    with pytest.raises(NotFound):  # the stand-in server: a test never asks the real site
        KaggleSource(context(kaggle, "t", "/api/v1")).open(FileItem("x", 1, key="x"))
