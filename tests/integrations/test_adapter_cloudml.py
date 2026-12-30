"""SageMaker, Vertex AI, Databricks and Azure ML against recorded answers: a stand-in boto3 client and a local server."""
import io
import json
import sys
import threading
import types
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

import pytest

from av_integrations import adapters
from av_integrations.adapters import cloudml
from av_integrations.core.http import Http
from av_plugin_sdk.context import Connection, Context
from av_plugin_sdk.errors import Damaged, NotFound, PluginError, Unsupported
from av_plugin_sdk.testing import SourceConformance
from av_plugin_sdk.types import FileItem, Scope
from golden_case import Golden

WHEN = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
AZURE = ("azureml://westeurope.api.azureml.ms/mlflow/v1.0/subscriptions/sub-1/resourceGroups/rg/providers/"
         "Microsoft.MachineLearningServices/workspaces/ws")
ARM = "/subscriptions/sub-1/resourceGroups/rg/providers/Microsoft.MachineLearningServices/workspaces/ws"


class Bucket:
    """A stand-in for the bucket reader: one tree per base address."""

    files = {"s3://b/out": {"model.tar.gz": b"weights"}, "gs://g/models": {"m1/saved.bin": b"vertex", "m1/b.txt": b"b"},
             "az://cont/path": {"data/train.csv": b"a,b"}}
    contexts: list = []

    def __init__(self, base, context):
        known = next((k for k in self.files if base == k or base.startswith(k + "/")), None)
        if known is None:
            raise NotFound(base)
        self.contexts.append(context)
        prefix = base[len(known) + 1:] + "/" if base != known else ""
        self.location = base
        self.data = {name[len(prefix):]: body for name, body in self.files[known].items() if name.startswith(prefix)}
        self.sizes = {name: len(body) for name, body in self.data.items()}

    def open(self, path, offset=0):
        return io.BytesIO(self.data[path][offset:])


@pytest.fixture(autouse=True)
def bucket(monkeypatch):
    Bucket.contexts = []
    monkeypatch.setattr(cloudml, "Tree", Bucket)


def read(source, item):
    with source.open(item) as handle:
        return handle.read()


class Boto:
    """Recorded SageMaker answers, two pages of model package groups."""

    fail = ""

    def __getattr__(self, method):
        def call(**wanted):
            if method == self.fail:
                raise RuntimeError("secret detail")
            return getattr(self, "_" + method)(**wanted)
        return call

    def _list_model_package_groups(self, NextToken=None):
        if NextToken:
            return {"ModelPackageGroupSummaryList": [{"ModelPackageGroupName": "empty"}]}
        return {"ModelPackageGroupSummaryList": [{"ModelPackageGroupName": "cats"}], "NextToken": "2"}

    def _list_model_packages(self, ModelPackageGroupName, ModelPackageType, NextToken=None):
        assert ModelPackageType == "Versioned"
        if ModelPackageGroupName == "empty":
            return {"ModelPackageSummaryList": []}
        return {"ModelPackageSummaryList": [
            {"ModelPackageArn": "arn:2", "ModelPackageVersion": 2, "ModelApprovalStatus": "Rejected"},
            {"ModelPackageArn": "arn:1", "ModelPackageVersion": 1, "ModelApprovalStatus": "Approved",
             "CreationTime": WHEN}]}

    def _describe_model_package(self, ModelPackageName):
        if ModelPackageName == "arn:2":
            return {}
        return {"ModelPackageDescription": "first", "InferenceSpecification": {"Containers": [
            {"Image": "ecr/img:1", "ModelDataUrl": "s3://b/out/model.tar.gz"},
            {"Image": "ecr/side", "ModelDataSource": {"S3DataSource": {"S3Uri": "s3://nowhere/x/model"}}}]}}

    def _list_training_jobs(self):
        return {"TrainingJobSummaries": [{"TrainingJobName": "job-1"}]}

    def _describe_training_job(self, TrainingJobName):
        return {"TrainingJobStatus": "Completed", "CreationTime": WHEN, "TrainingEndTime": "2026-01-03T00:00:00Z",
                "HyperParameters": {"lr": "0.1"}, "AlgorithmSpecification": {"TrainingImage": "ecr/train"},
                "FinalMetricDataList": [{"MetricName": "loss", "Value": 0.5, "Timestamp": WHEN}],
                "ModelArtifacts": {"S3ModelArtifacts": "s3://b/out/"},
                "InputDataConfig": [{"ChannelName": "train", "DataSource": {"S3DataSource": {"S3Uri": "s3://b/in"}}}]}

    def _list_experiments(self):
        return {"ExperimentSummaries": [{"ExperimentName": "exp"}]}

    def _list_trial_components(self, ExperimentName):
        return {"TrialComponentSummaries": [{"TrialComponentName": "trial-1"}]}

    def _describe_trial_component(self, TrialComponentName):
        return {"Status": {"PrimaryStatus": "Completed"}, "StartTime": WHEN,
                "Parameters": {"epochs": {"NumberValue": 3}, "opt": {"StringValue": "adam"}},
                "Metrics": [{"MetricName": "acc", "Last": 0.9, "Min": 0.1, "Max": 0.9, "Count": 3, "TimeStamp": WHEN}]}


def sagemaker(monkeypatch):
    client = Boto()
    monkeypatch.setattr(cloudml.SageMakerSource, "_client", lambda self: client)
    return adapters.create("sagemaker"), client


class TestSageMaker(Golden, SourceConformance):
    @pytest.fixture(autouse=True)
    def stand_in(self, monkeypatch, bucket):
        client = Boto()
        monkeypatch.setattr(cloudml.SageMakerSource, "_client", lambda self: client)

    def make_source(self, context):
        return adapters.create("sagemaker", context)

    def location(self):
        return "sagemaker://eu-central-1"


def test_sagemaker_versions_jobs_and_components(monkeypatch):
    source, _ = sagemaker(monkeypatch)
    seen = source.inspect("sagemaker://eu-central-1", Scope())
    assert (seen.runs, seen.platform) == (4, "sagemaker")
    assert {w.code for w in seen.warnings} == {"not-reachable"}
    first, second, job, trial = source.runs(Scope())
    assert (first.name, first.status, first.started, first.tags) == (
        "cats/1", "approved", "2026-01-02T03:04:05Z", {"image": "ecr/img:1"})
    model, gone = first.artifacts
    assert (model.path, read(source, model)) == ("models/cats/1/0/model.tar.gz", b"weights")
    assert gone.reference == "s3://nowhere/x/model" and gone.path == "models/cats/1/1/model"
    assert first.extra["images"] == ["ecr/side"] and second.artifacts == () and second.status == "rejected"
    assert (job.params, job.status, job.extra["inputs"]) == ({"lr": "0.1"}, "completed", {"train": "s3://b/in"})
    assert job.metrics[0].points[0].value == 0.5 and job.artifacts[0].path == "jobs/job-1/model.tar.gz"
    assert trial.params == {"epochs": 3, "opt": "adam"} and trial.metrics[0].points[0].step == 3
    assert trial.extra["metric_summary"] == {"acc": {"Min": 0.1, "Max": 0.9, "Count": 3}}


@pytest.mark.parametrize("method", ["list_model_package_groups", "describe_model_package"])
def test_sagemaker_errors_name_only_their_type(monkeypatch, method):
    source, client = sagemaker(monkeypatch)
    client.fail = method
    with pytest.raises(PluginError) as raised:
        source.inspect("sagemaker://eu-central-1", Scope())
    assert "RuntimeError" in str(raised.value) and "secret detail" not in str(raised.value)


@pytest.mark.parametrize("method", ["_list", "_describe"])
def test_sagemaker_passes_its_own_errors_on(monkeypatch, method):
    source = adapters.create("sagemaker")

    def refuse(self):
        raise Unsupported("no boto3")

    monkeypatch.setattr(cloudml.SageMakerSource, "_client", refuse)
    with pytest.raises(Unsupported):
        list(source._list("list_experiments", "x")) if method == "_list" else source._describe("describe_training_job")


def test_sagemaker_makes_a_client_with_the_connections_keys(monkeypatch):
    made = []
    session = types.SimpleNamespace(client=lambda name: name)
    boto3 = types.SimpleNamespace(session=types.SimpleNamespace(Session=lambda **kw: made.append(kw) or session))
    monkeypatch.setitem(sys.modules, "boto3", boto3)
    connection = Connection("aws", "sagemaker", "", "shh", {"AWS_ACCESS_KEY_ID": "id"})
    for context in (Context(connection=connection), Context()):
        source = adapters.create("sagemaker", context)
        source._open_location("sagemaker://eu-central-1")
        assert source._client() == source._client() == "sagemaker"
    assert made == [{"region_name": "eu-central-1", "aws_access_key_id": "id", "aws_secret_access_key": "shh"},
                    {"region_name": "eu-central-1"}]
    monkeypatch.setitem(sys.modules, "boto3", None)
    source._open_location("sagemaker://eu-central-1")
    with pytest.raises(Unsupported):
        source._client()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, body, status=200):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        self.answer(json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}"))

    def do_GET(self):
        self.answer({})

    def answer(self, body):
        parts = urlsplit(self.path)
        path = unquote(parts.path)
        query = {k: v[0] for k, v in parse_qs(parts.query).items()}
        self.server.seen.append((self.command, path, query, body))
        found = self.server.answers(self, path, query, body)
        self.send({"error": "none"}, 404) if found is None else self.send(found)


@pytest.fixture
def serve():
    started = []

    def make(answers):
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.answers, server.seen = answers, []
        server.url = f"http://127.0.0.1:{server.server_address[1]}"
        threading.Thread(target=server.serve_forever, daemon=True).start()
        started.append(server)
        return server

    yield make
    for server in started:
        server.shutdown()
        server.server_close()


def vertex_answers(handler, path, query, body):
    parent = "/v1/projects/my-project/locations/europe-west4"
    name = "projects/my-project/locations/europe-west4"
    if path == f"{parent}/models":
        return {"models": [{"name": f"{name}/models/7@1", "displayName": "Cats"}]}
    if path == f"{parent}/models/7:listVersions":
        if "pageToken" not in query:
            return {"models": [{"versionId": "2"}], "nextPageToken": "n"}
        return {"models": [{"versionId": "1", "versionAliases": ["default", "best"], "artifactUri": "gs://g/models/m1",
                            "containerSpec": {"imageUri": "gcr/i"}, "createTime": "2026-01-01T00:00:00Z"}]}
    if path == f"{parent}/metadataStores/default/contexts":
        if "system.ExperimentRun" in query["filter"]:
            return {"contexts": [{"name": f"{name}/contexts/r1", "displayName": "run-1", "parentContexts": ["e"],
                                  "createTime": "2026-01-02T00:00:00Z", "labels": {"team": "a"},
                                  "metadata": {"_params": {"lr": 0.1}, "_metrics": {"loss": 1.5, "note": "x"},
                                               "_state": "COMPLETE"}}]}
        return {"contexts": [{"name": "e", "displayName": "exp-1"}]}


def vertex(server):
    return adapters.create("vertex", Context(connection=Connection(
        "g", "vertex", "", "token", {"url": server.url, "allow_private": "true"})))


def test_vertex_versions_and_experiment_runs(serve):
    source = vertex(serve(vertex_answers))
    seen = source.inspect("vertex://my-project/europe-west4", Scope())
    assert (seen.runs, seen.files) == (3, 2)
    one, two, run = source.runs(Scope())
    assert (one.name, one.tags) == ("Cats/1", {"aliases": "default,best", "image": "gcr/i"})
    assert [(i.path, read(source, i)) for i in one.artifacts] == [
        ("models/Cats/1/b.txt", b"b"), ("models/Cats/1/saved.bin", b"vertex")]
    assert two.artifacts == () and two.name == "Cats/2"
    assert (run.name, run.experiment, run.status, run.params, run.tags) == (
        "run-1", "exp-1", "complete", {"lr": 0.1}, {"team": "a"})
    assert run.metrics[0].name == "loss" and run.extra["unplotted"] == {"note": 1}


def test_vertex_needs_a_token_and_an_address():
    source = adapters.create("vertex")
    with pytest.raises(NotFound, match="needs a connection"):
        source.inspect("vertex://my-project/europe-west4", Scope())
    with pytest.raises(NotFound, match="not a vertex address"):
        source.inspect("vertex://x", Scope())


def test_pages_that_never_end_and_too_many_entries(monkeypatch):
    with pytest.raises(Damaged, match="never end"):
        list(cloudml._paged(lambda extra: {"v": [], "nextPageToken": "a"}, "v"))
    monkeypatch.setattr(cloudml, "_MAX", 1)
    with pytest.raises(Damaged, match="more than 1"):
        list(cloudml._paged(lambda extra: {"v": [1, 2]}, "v"))


def test_a_bucket_name_that_is_not_usable_is_refused(monkeypatch):
    monkeypatch.setitem(Bucket.files, "s3://b/out", {"../x": b""})
    with pytest.raises(Damaged):
        list(cloudml.CloudFiles().items("s3://b/out/", "f", Context(), []))


def test_a_platforms_secret_reaches_only_its_own_storage():
    context = Context(connection=Connection("p", "vertex", "", "token", {"region": "x"}))
    for signed, address in (("gs", "gs://g/models"), ("gs", "s3://b/out"), ("", "gs://g/models")):
        list(cloudml.CloudFiles(signed).items(address, "f", context, []))
    assert [c.connection.secret for c in Bucket.contexts] == ["token", "", ""]
    assert Bucket.contexts[-1].connection.options == {"region": "x"}


def test_files_of_other_kinds_are_references_and_unknown_keys_are_not_there():
    files, warnings = cloudml.CloudFiles(), []
    (item,) = files.items("https://x.example/model", "f", Context(), warnings)
    assert item.reference == "https://x.example/model" and warnings
    (missing,) = files.items("s3://b/out/none", "f", Context(), warnings)
    assert missing.reference == "s3://b/out/none"
    for key in ("cloud:s3://other\0a", "document:none", "file:x"):
        with pytest.raises(NotFound):
            files.open(FileItem("a", 0, key=key), 0)


def databricks_answers(volume):
    def answers(handler, path, query, body):
        base = f"http://{handler.headers['Host']}"
        api = "/api/2.0/mlflow/"
        if path == api + "experiments/search":
            return {"experiments": [{"experiment_id": "1", "name": "/Users/a/exp"}]}
        if path == api + "runs/search":
            root = "dbfs:/Volumes/c/s/v" if volume else "dbfs:/databricks/mlflow-tracking/1/r1/artifacts"
            return {"runs": [{"info": {"run_id": "r1", "run_name": "one", "status": "FINISHED", "start_time": 1000,
                                       "artifact_uri": root}, "data": {}}]}
        if path == api + "artifacts/list":
            return {"files": [{"path": "model.bin", "file_size": 5}]}
        if path == api + "artifacts/credentials-for-read":
            if handler.server.refuse:
                return {"credential_infos": []}
            return {"credential_infos": [{"signed_uri": f"{base}/signed", "headers": [{"name": "x-ms", "value": "1"}]}]}
        if path in ("/signed", "/api/2.0/fs/files/Volumes/c/s/v/model.bin"):
            return b"bytes"
        if path == api + "model-versions/search":
            return None
        catalog = "/api/2.1/unity-catalog/models"
        if path == catalog:
            return {"registered_models": [{"full_name": "c.s.m"}]}
        if path == catalog + "/c.s.m":
            return {"aliases": [{"version_num": 1, "alias_name": "champion"}]}
        if path == catalog + "/c.s.m/versions":
            return {"model_versions": [{"version": 1, "run_id": "r1"}]}
    return answers


def databricks(server):
    server.refuse = False
    context = Context(connection=Connection("d", "databricks", "", "token", {"allow_private": "true"}))
    return adapters.create("databricks", context), "databricks+" + server.url


@pytest.mark.parametrize("volume", [False, True])
def test_databricks_runs_artifacts_and_catalog_models(serve, volume):
    server = serve(databricks_answers(volume))
    source, location = databricks(server)
    seen = source.inspect(location, Scope())
    assert (seen.platform, seen.runs, seen.files) == ("databricks", 1, 1)
    (run,) = source.runs(Scope())
    assert run.extra["model_versions"] == [{"name": "c.s.m", "version": "1", "aliases": ["champion"]}]
    assert read(source, run.artifacts[0]) == b"bytes"


def test_databricks_without_an_address_to_read_from(serve):
    server = serve(databricks_answers(False))
    source, location = databricks(server)
    source.inspect(location, Scope())
    (run,) = source.runs(Scope())
    server.refuse = True
    with pytest.raises(NotFound, match="no address"):
        source.open(run.artifacts[0])


def test_databricks_addresses_only():
    source = adapters.create("databricks")
    assert source.detect("https://x") is None and source.detect("databricks+https://x.example").needs_auth
    with pytest.raises(NotFound):
        source.inspect("https://x", Scope())
    assert source._choose("databricks+https://x.example")[1] == "databricks+https://x.example"


def azure_answers(handler, path, query, body):
    api = "/api/2.0/mlflow/"
    host = f"http://{handler.headers['Host']}"
    if path == api + "experiments/search":
        return {"experiments": [{"experiment_id": "1", "name": "exp"}]}
    if path == api + "runs/search":
        return {"runs": [{"info": {"run_id": "r1", "run_name": "one", "status": "FINISHED", "start_time": 1000},
                          "data": {}}]}
    if path == api + "artifacts/list":
        return {"files": [{"path": "log.txt", "file_size": 3}]}
    if path == "/get-artifact":
        return b"log"
    if path == api + "model-versions/search":
        return {}
    if path == ARM + "/models":
        if "page" not in query:
            return {"value": [{"name": "m"}], "nextLink": f"{host}{ARM}/models?page=2"}
        return {"value": []}
    if path == ARM + "/models/m/versions":
        return {"value": [
            {"name": "1", "properties": {"modelUri": "azureml://subscriptions/s/datastores/blob/paths/path/data",
                                         "modelType": "custom_model", "isArchived": True, "tags": {"k": "v"}},
             "systemData": {"createdAt": "2026-01-01T00:00:00Z"}},
            {"name": "2", "properties": {"modelUri": "https://acc.blob.core.windows.net/cont/path/data/train.csv"}},
            {"name": "3", "properties": {"modelUri": "azureml://jobs/j/outputs/o"}}]}
    if path == ARM + "/datastores/blob":
        return {"properties": {"containerName": "cont"}}
    if path == ARM + "/datastores/bare":
        return {}
    if path == ARM + "/data":
        return {"value": [{"name": "d"}]}
    if path == ARM + "/data/d/versions":
        return {"value": [{"name": "1", "properties": {"dataType": "uri_folder", "dataUri":
                           "azureml://subscriptions/s/datastores/bare/paths/x"}}, {"name": "2", "properties": {}}]}
    if path == ARM + "/environments":
        return {"value": [{"name": "env"}]}
    if path == ARM + "/environments/env/versions":
        return {"value": [{"name": "4", "properties": {"image": "docker/x"}}]}


def azure(server):
    context = Context(connection=Connection("a", "azureml", "", "token", {"allow_private": "true"}),
                      http=Http(server.url, allow_private=True))
    return adapters.create("azureml", context)


def test_azure_runs_models_data_and_environments(serve):
    source = azure(serve(azure_answers))
    seen = source.inspect(AZURE, Scope())
    assert seen.runs == 7
    run, one, two, three, data, empty, env = source.runs(Scope())
    assert run.name == "one" and read(source, run.artifacts[0]) == b"log"
    assert (one.name, one.status, one.tags) == ("m/1", "archived", {"k": "v"})
    assert [read(source, i) for i in one.artifacts] == [b"a,b"] == [read(source, i) for i in two.artifacts]
    assert three.artifacts[0].reference == "azureml://jobs/j/outputs/o"
    assert data.artifacts[0].reference.startswith("azureml://") and data.extra["type"] == "uri_folder"
    assert empty.artifacts == ()
    assert json.loads(read(source, env.artifacts[0])) == {"image": "docker/x"}
    assert Bucket.contexts and all(c.connection.secret == "" for c in Bucket.contexts)


def test_azure_address(serve):
    source = adapters.create("azureml")
    assert source.detect(AZURE).platform == "azureml" and source.detect("azureml://elsewhere") is None


def test_a_job_can_be_narrowed_to_one_holding(monkeypatch):
    from av_plugin_sdk.types import Scope

    listed = {"list_model_package_groups": [{"ModelPackageGroupName": "bert"}, {"ModelPackageGroupName": "gpt"}],
              "list_training_jobs": [{"TrainingJobName": "j1"}], "list_experiments": [{"ExperimentName": "e1"}],
              "list_model_packages": [{"ModelPackageVersion": 1}], "list_trial_components": [{"TrialComponentName": "c"}]}
    source = cloudml.SageMakerSource()
    source._open_location("sagemaker://eu-west-1")
    monkeypatch.setattr(source, "_list", lambda method, field, **wanted: iter(listed[method]))
    monkeypatch.setattr(source, "_package", lambda name, entry: name)
    monkeypatch.setattr(source, "_training", lambda name: name)
    monkeypatch.setattr(source, "_component", lambda experiment, name: experiment)
    assert list(source.holdings()) == [("model", "bert"), ("model", "gpt"), ("training job", "j1"),
                                       ("experiment", "e1")]
    assert list(source._runs(Scope(select=("gpt",)))) == ["gpt"]
    assert list(source._runs(Scope(select=("j1", "e1")))) == ["j1", "e1"]


def test_vertex_holdings_and_their_selection(monkeypatch):
    from types import SimpleNamespace

    from av_plugin_sdk.types import Scope

    def get(path, field, **params):
        if path.endswith("/models"):
            return iter([{"name": "projects/p/models/1@2", "displayName": "bert"}, {"name": "projects/p/models/gpt"}])
        if path.endswith(":listVersions"):
            return iter([{"versionId": "1"}])
        kind = "system.ExperimentRun" if "ExperimentRun" in params["filter"] else "system.Experiment"
        return iter([{"name": f"c/{kind}", "displayName": "tune"}])

    source = cloudml.VertexSource()
    source._open_location("vertex://my-project/europe-west4")
    monkeypatch.setattr(source, "_get", get)
    monkeypatch.setattr(source, "_version", lambda display, name, version: display)
    monkeypatch.setattr(source, "_experiment_run", lambda run, known: SimpleNamespace(experiment="tune"))
    assert list(source.holdings()) == [("model", "bert"), ("model", "gpt"), ("experiment", "tune")]
    assert list(source._runs(Scope(select=("gpt",)))) == ["gpt"]
    assert [r.experiment for r in source._runs(Scope(select=("tune",)))] == ["tune"]
