"""Exports to buckets, the Hub, MLflow and a registry, each against a stand-in or a real local one."""
from __future__ import annotations

import json
import os
import sys
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from av_integrations import remotes_io
from av_integrations import adapters
from av_integrations.migration import engine, export_remote
from av_integrations.migration.state import MigrationError
from av_plugin_sdk.context import Connection, Context
from av_plugin_sdk.errors import NotFound
from av_plugin_sdk.types import Scope

sys.path.append(str(Path(__file__).parent))
sys.path.append(str(Path(__file__).parents[1] / "integrations"))
import test_adapter_oci as oci_stand_in  # noqa: E402
import test_export  # noqa: E402

av, repo, no_real_registry = test_export.av, test_export.repo, test_export.no_real_registry
pytestmark = test_export.pytestmark


def test_a_bucket_gets_one_version_and_is_not_overwritten(repo, tmp_path, monkeypatch):
    bucket = tmp_path / "bucket"
    bucket.mkdir()
    monkeypatch.setattr(remotes_io, "open_source", lambda url, allow_private=False: remotes_io.FolderSource(str(bucket)))
    done = export_remote.to_storage("s3", repo, "s3://team/project", ref="v2")
    assert done["files"] == 4 and (bucket / "a.txt").read_bytes() == b"one more\n"
    assert len(json.loads((bucket / "av-export.json").read_text())["files"]) == 4
    assert "a.txt" in (bucket / "SHA256SUMS").read_text()
    with pytest.raises(MigrationError, match="not empty"):
        export_remote.to_storage("s3", repo, "s3://team/project")
    assert export_remote.to_storage("s3", repo, "s3://team/project", overwrite=True)["files"] == 4


def test_a_bucket_that_fails_is_reported(repo, monkeypatch):
    def refuse(url, allow_private=False):
        raise remotes_io.SourceError("denied", "no access")

    monkeypatch.setattr(remotes_io, "open_source", refuse)
    with pytest.raises(MigrationError, match="no access"):
        export_remote.to_storage("gcs", repo, "gs://team/project")


def test_what_cannot_be_planned(repo):
    for kind, dest, words in (("ftp", "x", "not a destination"), ("azure", "s3://a/b", "az://"),
                              ("oci", "nowhere", "HOST/NAME:TAG"), ("huggingface", "justone", "ORG/NAME")):
        with pytest.raises(MigrationError, match=words):
            export_remote.plan(kind, repo, dest)
    (repo / "av-export.json").write_bytes(b"{}")
    av("add", "av-export.json")
    av("commit", "-m", "clash", "--no-upload")
    with pytest.raises(MigrationError, match="writes itself"):
        export_remote.to_storage("s3", repo, "s3://team/project")


class Hub:
    """What the export asks of `HfApi`, kept in memory."""

    def __init__(self, exists=False):
        self.exists, self.commits, self.tags, self.created, self.files = exists, [], {}, None, {}

    def repo_exists(self, repo_id, repo_type):
        return self.exists

    def create_repo(self, repo_id, **kwargs):
        self.created = (repo_id, kwargs)

    def create_commit(self, repo_id, operations, **kwargs):
        for operation in operations:
            if hasattr(operation, "path_or_fileobj"):
                self.files[operation.path_in_repo] = Path(operation.path_or_fileobj).read_bytes()
            else:
                del self.files[operation.path_in_repo]
        self.commits.append(kwargs)
        return SimpleNamespace(oid=f"oid{len(self.commits)}")

    def create_tag(self, repo_id, tag, revision, **kwargs):
        self.tags[tag] = revision


def test_the_hub_gets_the_first_parent_history_into_a_private_repository(repo):
    av("rm", "a.txt")
    av("commit", "-m", "gone\n\nwhy", "--no-upload")
    hub = Hub()
    done = export_remote.to_huggingface(repo, "datasets/team/set", api=hub)
    assert hub.created == ("team/set", {"repo_type": "dataset", "private": True, "exist_ok": False})
    assert done["tags"] == ["v1", "v2"] and done["branches_left_out"] == ["side"]
    assert "a.txt" not in hub.files and hub.files["side.txt"] == b"side\n"
    assert hub.commits[0]["commit_message"] == "first" and "Aether-Vault commit" in hub.commits[0]["commit_description"]
    assert hub.commits[-1]["commit_message"] == "gone" and "why" in hub.commits[-1]["commit_description"]
    with pytest.raises(MigrationError, match="exists on the Hub"):
        export_remote.to_huggingface(repo, "team/model", api=Hub(exists=True))
    assert export_remote.to_huggingface(repo, "hf://team/model", api=Hub(exists=True), overwrite=True)["commits"] == 4


def test_a_merge_that_changes_nothing_still_carries_its_tag(repo):
    for branch, message in (("other", "x there"), ("main", "x here")):
        if branch == "other":
            av("branch", "other")
        av("switch", branch)
        (repo / "x.txt").write_bytes(b"x")
        av("add", "x.txt")
        av("commit", "-m", message, "--no-upload")
    av("merge", "other", "-m", "same on both sides")
    av("tag", "v3")
    hub = Hub()
    done = export_remote.to_huggingface(repo, "team/model", api=hub)
    assert done["commits"] == 5 and hub.tags["v3"] == f"oid{len(hub.commits)}" and len(hub.commits) == 4


def test_mlflow_through_a_server_leaves_the_place_of_files_to_it(repo):
    asked = {}

    class Client:
        def get_experiment_by_name(self, name):
            return None

        def create_experiment(self, name, artifact_location):
            asked["location"] = artifact_location
            return "1"

        def create_run(self, experiment, **kwargs):
            return SimpleNamespace(info=SimpleNamespace(run_id="r"))

        def __getattr__(self, name):
            return lambda *args, **kwargs: None

    assert export_remote.to_mlflow(repo, "http://tracking.example", "moved", client=Client())["runs"] == 3
    assert asked == {"location": None}


def test_a_repository_without_commits_has_nothing_to_give(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    av("init", "--yes", "--no-repl", "--mode", "local")
    with pytest.raises(MigrationError, match="no commit"):
        export_remote.plan("s3", tmp_path, "s3://a/b")


def test_mlflow_gets_a_run_per_commit(repo, tmp_path):
    mlflow = pytest.importorskip("mlflow")
    (repo / "data" / "m.txt").write_bytes(b"m")
    av("add", "data/m.txt")
    av("commit", "-m", "scored", "--metric", "val loss=0.5", "--no-upload")
    uri = f"sqlite:///{(tmp_path / 'ml.db').as_posix()}"
    done = export_remote.to_mlflow(repo, uri, "moved")
    assert done["runs"] == 4
    client = mlflow.tracking.MlflowClient(uri)
    runs = client.search_runs([client.get_experiment_by_name("moved").experiment_id])
    last = next(r for r in runs if r.data.tags["mlflow.runName"] == "scored")
    assert last.data.metrics == {"val loss": 0.5}
    assert [f.path for f in client.list_artifacts(last.info.run_id, "data")] == ["data/m.txt"]
    with pytest.raises(MigrationError, match="already holds runs"):
        export_remote.to_mlflow(repo, uri, "moved")
    assert export_remote.to_mlflow(repo, uri, "moved", overwrite=True)["runs"] == 4


class Registry(oci_stand_in.Registry):
    """The read stand-in, taking pushes too."""

    blobs: dict = {}
    pushed: dict = {}

    def do_HEAD(self):
        kind, name = self.path.rsplit("/", 2)[1:]
        found = self.blobs if kind == "blobs" else self.pushed
        self.send_response(200 if name in found else 404)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        kind, name = urlsplit(self.path).path.rsplit("/", 2)[1:]
        found = self.blobs if kind == "blobs" else self.pushed
        self.send(200 if name in found else 404, found.get(name, b""),
                  [("Content-Type", "application/vnd.oci.image.manifest.v1+json")])

    def do_POST(self):
        self.send(202, headers=[("Location", "/upload/1?state=x")])

    def do_PUT(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        url = urlsplit(self.path)
        if url.path.startswith("/upload/"):
            self.blobs[parse_qs(url.query)["digest"][0]] = body
        else:
            self.pushed[url.path.rsplit("/", 1)[1]] = body
        self.send(201)


def test_a_registry_gets_a_version_our_own_source_reads_back(repo):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Registry)
    Thread(target=server.serve_forever, daemon=True).start()
    host = f"127.0.0.1:{server.server_port}"
    local = Connection("", "oci", options={"allow_private": "true", "plain_http": "true"})
    try:
        done = export_remote.to_oci(repo, f"oci://{host}/team/model:v2", connection=local)
        assert done["files"] == 4
        source = adapters.create("oci", Context(connection=local))
        location = f"oci://{host}/team/model:v2"
        revision = list(source.revisions(source.inspect(location, Scope()) and Scope()))[0]
        got = {item.path: source.open(item).read() for item in source.files(revision.id)}
        assert got["a.txt"] == b"one more\n" and got["weights.bin"] == test_export.BIG
        with pytest.raises(MigrationError, match="exists"):
            export_remote.to_oci(repo, f"{host}/team/model:v2", connection=local)
        export_remote.to_oci(repo, f"{host}/team/model:v2", connection=local, overwrite=True)
    finally:
        server.shutdown()
        Registry.blobs.clear()
        Registry.pushed.clear()


def test_a_registry_without_an_upload_address(repo):
    class Silent:
        def request(self, method, path, **kwargs):
            if method == "HEAD":
                raise NotFound("no")
            return SimpleNamespace(headers={}, __enter__=None, __exit__=None, close=lambda: None)

    class Started:
        headers: dict = {}

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    silent = Silent()
    silent.request = lambda method, path, **kwargs: (_ for _ in ()).throw(NotFound("no")) if method == "HEAD" else Started()
    with pytest.raises(MigrationError, match="upload address"):
        export_remote._upload(silent, "team/model", b"x")


def test_the_command_for_the_new_targets(repo, tmp_path, monkeypatch):
    bucket = tmp_path / "bucket"
    bucket.mkdir()
    monkeypatch.setattr(remotes_io, "open_source", lambda url, allow_private=False: remotes_io.FolderSource(str(bucket)))
    assert "Would write" in av("migrate", "to", "s3", "s3://team/p", "--dry-run")
    assert "4 file(s)" in av("migrate", "to", "s3", "s3://team/p")
    out = json.loads(av("--output", "json", "migrate", "to", "dvc", str(tmp_path / "d")))
    assert out["data"]["to"] == "dvc"
    assert "DVC cache" in av("migrate", "to", "dvc", str(tmp_path / "e"))
    monkeypatch.setattr(export_remote, "to_huggingface", lambda *a, **k: {
        "repository": "t/m", "commits": 2, "tags": [], "branches_left_out": ["side"], "tags_left_out": [],
        "destination": "t/m"})
    assert "Left out: side" in av("migrate", "to", "huggingface", "t/m")
    monkeypatch.setattr(export_remote, "to_mlflow", lambda *a, **k: {"experiment": a[2], "runs": 3, "files": 4,
                                                                     "destination": a[1]})
    assert "experiment repo: 3 run(s)" in av("migrate", "to", "mlflow", "http://127.0.0.1:5000")
    monkeypatch.setattr(export_remote, "to_oci", lambda *a, **k: {
        "destination": a[1], "files": 1, "commit": "c" * 64, "allowed": k["connection"].options["allow_private"]})
    assert "Written to h/n:1" in av("migrate", "to", "oci", "h/n:1", "--allow-private")
    signed = Connection("work", "oci", secret="s3cret")
    monkeypatch.setattr(engine, "signed_in", lambda *a, **k: signed)
    assert "s3cret" not in av("migrate", "to", "oci", "h/n:1", "--connection", "work", "--allow-private")
    refused = test_export.CliRunner().invoke(test_export.cli, ["migrate", "to", "s3", "s3://a/b", "--connection", "w"])
    assert refused.exit_code == 15, refused.output
    assert os.listdir(bucket)
