"""Cloud ML platforms: Amazon SageMaker (`sagemaker://REGION`), Google Vertex AI (`vertex://PROJECT/LOCATION`), Azure
Machine Learning (its MLflow tracking address, `azureml://...`) and Databricks (`databricks+https://HOST`). Read only and
tested with recorded answers. Model files in buckets are copied through the storage adapters; what cannot be reached is
kept as a reference."""
from __future__ import annotations

import io
import json
import re
from collections.abc import Iterator
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any, BinaryIO, ClassVar
from urllib.parse import quote, urlsplit

from av_plugin_sdk.context import Connection, Context
from av_plugin_sdk.errors import Damaged, NotFound, PluginError, Unsupported
from av_plugin_sdk.mapping import Field
from av_plugin_sdk.testing import safe_path
from av_plugin_sdk.types import Detection, FileItem, Inspection, RunRecord, Scope, Warn

from ..core.http import Http, stream_of
from .mlflow import MlflowSource, _Server
from .runsource import RunSource, series_of
from .tabletree import Tree

_MAX = 100_000
_SAGEMAKER = re.compile(r"sagemaker://([a-z]{2}(?:-[a-z]+)+-\d)/?")
_VERTEX = re.compile(r"vertex://([a-z][a-z0-9:.-]{4,62})/([a-z]+-[a-z]+\d)/?")
_AZURE = re.compile(r"azureml://([a-z0-9]+\.api\.azureml\.ms)/mlflow/v1\.0/subscriptions/([\w-]+)/resourceGroups/([\w.()-]+)"
                    r"/providers/Microsoft\.MachineLearningServices/workspaces/([\w-]+)/?")
_ARM, _ARM_VERSION = "https://management.azure.com", "2026-11-01"
_BUCKETS = ("s3", "gs", "az")


def _time(value: Any) -> str:
    if not value:
        return ""
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    return str(value)


def _paged(call: Any, field: str, token: str = "nextPageToken", ask: str = "pageToken") -> Iterator[Any]:
    """Every entry of a paged answer; `call(params)` returns one page."""
    params: dict[str, Any] = {}
    seen: set[str] = set()
    count = 0
    while True:
        page = call(params)
        for entry in page.get(field) or []:
            count += 1
            if count > _MAX:
                raise Damaged(f"more than {_MAX} entries")
            yield entry
        following = str(page.get(token) or "")
        if not following:
            return
        if following in seen:
            raise Damaged("the service's pages never end")
        seen.add(following)
        params = {ask: following}


def _unsigned(context: Context) -> Context:
    """The same settings without the secret, which belongs to the platform and not to a bucket."""
    connection = context.connection
    options = dict(connection.options) if connection else {}
    return Context(connection=Connection("storage", "storage", "", "", options), temporary=context._temporary)


class CloudFiles:
    """The files at a bucket address, and the reading of them. The connection's secret is used only for buckets of the
    scheme `signed`, the platform's own storage."""

    def __init__(self, signed: str = "") -> None:
        self.signed = signed
        self.trees: dict[str, Tree] = {}
        self.blobs: dict[str, bytes] = {}

    def items(self, address: str, folder: str, context: Context, warnings: list[Warn]) -> Iterator[FileItem]:
        """The object at `address`, or everything below it; a reference when it cannot be listed."""
        scheme, separator, rest = address.partition("://")
        bucket, _, path = rest.partition("/")
        if not separator or scheme not in _BUCKETS or not bucket:
            yield self._reference(address, folder, warnings)
            return
        path = path.rstrip("/")
        if scheme != self.signed:
            context = _unsigned(context)
        try:
            tree, found = self._tree(f"{scheme}://{bucket}/{path}".rstrip("/"), context), [""]
            if tree.sizes:  # the address is a folder
                base, found = tree.location, sorted(tree.sizes)
            else:  # or one object: its folder is listed and the name picked
                parent, _, name = path.rpartition("/")
                tree = self._tree(f"{scheme}://{bucket}/{parent}".rstrip("/"), context)
                base, found = tree.location, [name] if name in tree.sizes else []
        except PluginError:
            yield self._reference(address, folder, warnings)
            return
        if not found:
            yield self._reference(address, folder, warnings)
        for entry in found:
            relative = f"{folder}/{entry}"
            if not safe_path(relative):
                raise Damaged(f"the bucket holds {entry[:80]!r}, which is not a usable name")
            yield FileItem(relative, tree.sizes[entry], key=f"cloud:{base}\0{entry}")

    def _tree(self, address: str, context: Context) -> Tree:
        tree = self.trees.get(address) or Tree(address, context)
        self.trees[tree.location] = tree
        return tree

    def _reference(self, address: str, folder: str, warnings: list[Warn]) -> FileItem:
        warnings.append(Warn("not-reachable", "files that cannot be read from here are only referenced", address[:200]))
        name = re.sub(r"[^\w.-]+", "_", address.rstrip("/").rsplit("/", 1)[-1]).strip(".") or "files"
        return FileItem(f"{folder}/{name}", 0, reference=address)

    def document(self, path: str, body: Any) -> FileItem:
        data = json.dumps(body, indent=1, sort_keys=True, default=str).encode()
        self.blobs[path] = data
        return FileItem(path, len(data), key=f"document:{path}")

    def open(self, item: FileItem, offset: int) -> BinaryIO:
        kind, _, value = item.key.partition(":")
        if kind == "document" and value in self.blobs:
            return io.BytesIO(self.blobs[value][offset:])
        if kind == "cloud":
            base, _, entry = value.partition("\0")
            if base in self.trees:
                return self.trees[base].open(entry, offset)
        raise NotFound(f"{item.path} is not there")


def _folder(*parts: Any) -> str:
    return "/".join(re.sub(r"[^\w.=-]+", "_", str(p)).strip(".") or "_" for p in parts)


class _Cloud(RunSource):
    TESTED = "recorded"
    LEVEL = 2
    VERSION = "1.0.0"
    ADDRESS: ClassVar[re.Pattern[str]]
    SIGNED: ClassVar[str] = ""

    cloud: CloudFiles
    match: re.Match[str]
    _http: Any = None

    def detect(self, location: str) -> Detection | None:
        return Detection(self.PLATFORM, location, needs_auth=True) if self.ADDRESS.fullmatch(location) else None

    def _open_location(self, location: str) -> str:
        match = self.ADDRESS.fullmatch(location)
        if not match:
            raise NotFound(f"{location} is not a {self.PLATFORM} address")
        self.match, self.cloud, self._http = match, CloudFiles(self.SIGNED), None
        return location

    def _secret(self) -> str:
        connection = self.context.connection
        return connection.secret if connection else ""

    def _option(self, name: str, default: str = "") -> str:
        connection = self.context.connection
        return connection.options.get(name, default) if connection else default

    def _web(self, base: str) -> Any:
        secret = self._secret()
        if not secret and self.context.http is None:
            raise NotFound(f"{self.PLATFORM} needs a connection with a token (`av connection add`)")
        return self.context.http or Http(self._option("url") or base, headers={"Authorization": f"Bearer {secret}"},
                                         allow_private=self._option("allow_private") == "true")

    def open(self, item: FileItem, offset: int = 0) -> BinaryIO:
        return self.cloud.open(item, offset)


class SageMakerSource(_Cloud):
    """Amazon SageMaker: training jobs, model packages and experiments."""

    PLATFORM = "sagemaker"
    SIGNED = "s3"
    ADDRESS = _SAGEMAKER
    SUMMARY = "Amazon SageMaker: registered models, training jobs and experiments"
    CHECKED_AGAINST = ("https://docs.aws.amazon.com/boto3/latest/reference/services/sagemaker.html", "2026-12-28")
    MAPPING: ClassVar[tuple[Field, ...]] = (
        Field("model package version", "run", "lossy", "one run per version"), Field("approval state", "run.status"),
        Field("model files", "files"), Field("container image", "run.tags"), Field("training job", "run"),
        Field("hyperparameters", "run.params"), Field("final metrics", "run.metrics"),
        Field("trial component metrics", "run.metrics", "lossy", "SageMaker lists only the last, smallest and largest"),
        Field("endpoints and pipelines", kind="not-mapped"),
    )

    def _client(self) -> Any:
        if self._http is None:
            try:
                import boto3
            except ImportError as error:
                raise Unsupported("SageMaker needs boto3: pip install aether-vault[s3]") from error
            keys: dict[str, Any] = {}
            if self._secret():
                keys = {"aws_access_key_id": self._option("AWS_ACCESS_KEY_ID"), "aws_secret_access_key": self._secret()}
            self._http = boto3.session.Session(region_name=self.match[1], **keys).client("sagemaker")
        return self._http

    def _list(self, method: str, field: str, **wanted: Any) -> Iterator[dict[str, Any]]:
        try:
            yield from _paged(lambda extra: getattr(self._client(), method)(**wanted, **extra), field, "NextToken",
                              "NextToken")
        except PluginError:
            raise
        except Exception as error:  # botocore's errors come with the client
            raise PluginError(f"SageMaker {method} failed: {type(error).__name__}") from error

    def _describe(self, method: str, **wanted: Any) -> dict[str, Any]:
        try:
            found: dict[str, Any] = getattr(self._client(), method)(**wanted)
            return found
        except PluginError:
            raise
        except Exception as error:
            raise PluginError(f"SageMaker {method} failed: {type(error).__name__}") from error

    def _files(self, address: str, folder: str) -> tuple[FileItem, ...]:
        return tuple(self.cloud.items(address, folder, self.context, self.warnings)) if address else ()

    def holdings(self) -> Iterator[tuple[str, str]]:
        """What a job can be narrowed to, as (kind, name)."""
        for group in self._list("list_model_package_groups", "ModelPackageGroupSummaryList"):
            yield "model", str(group["ModelPackageGroupName"])
        for job in self._list("list_training_jobs", "TrainingJobSummaries"):
            yield "training job", str(job["TrainingJobName"])
        for experiment in self._list("list_experiments", "ExperimentSummaries"):
            yield "experiment", str(experiment["ExperimentName"])

    def _runs(self, scope: Scope) -> Iterator[RunRecord]:
        for group in self._list("list_model_package_groups", "ModelPackageGroupSummaryList"):
            name = str(group["ModelPackageGroupName"])
            if scope.select and name not in scope.select:
                continue
            versions = self._list("list_model_packages", "ModelPackageSummaryList", ModelPackageGroupName=name,
                                  ModelPackageType="Versioned")
            for entry in sorted(versions, key=lambda v: int(v.get("ModelPackageVersion") or 0)):
                yield self._package(name, entry)
        for job in self._list("list_training_jobs", "TrainingJobSummaries"):
            if not scope.select or str(job["TrainingJobName"]) in scope.select:
                yield self._training(str(job["TrainingJobName"]))
        for experiment in self._list("list_experiments", "ExperimentSummaries"):
            name = str(experiment["ExperimentName"])
            if scope.select and name not in scope.select:
                continue
            for component in self._list("list_trial_components", "TrialComponentSummaries", ExperimentName=name):
                yield self._component(name, str(component["TrialComponentName"]))

    def _package(self, group: str, entry: dict[str, Any]) -> RunRecord:
        found = self._describe("describe_model_package", ModelPackageName=entry["ModelPackageArn"])
        number = int(entry.get("ModelPackageVersion") or 0)
        containers = (found.get("InferenceSpecification") or {}).get("Containers") or []
        files: list[FileItem] = []
        images = []
        for index, container in enumerate(containers):
            images.append(str(container.get("Image", "")))
            source = (container.get("ModelDataSource") or {}).get("S3DataSource") or {}
            address = str(container.get("ModelDataUrl") or source.get("S3Uri") or "")
            files += self._files(address, _folder("models", group, number, index))
        return RunRecord(
            str(entry["ModelPackageArn"]), f"{group}/{number}", f"model:{group}",
            str(entry.get("ModelApprovalStatus", "")).lower(), _time(entry.get("CreationTime")),
            tags={"image": images[0]} if images and images[0] else {}, artifacts=tuple(files),
            extra=self._extra(description=found.get("ModelPackageDescription"), images=images[1:],
                              metrics=found.get("ModelMetrics")))

    def _training(self, name: str) -> RunRecord:
        found = self._describe("describe_training_job", TrainingJobName=name)
        values: dict[str, list[tuple[int, Any, str]]] = {}
        for metric in found.get("FinalMetricDataList") or []:
            values.setdefault(str(metric["MetricName"]), []).append((0, metric.get("Value"), _time(metric.get("Timestamp"))))
        metrics, unplotted = series_of(values)
        output = str((found.get("ModelArtifacts") or {}).get("S3ModelArtifacts") or "")
        image = str((found.get("AlgorithmSpecification") or {}).get("TrainingImage") or "")
        inputs = {str(c.get("ChannelName")): str((c.get("DataSource") or {}).get("S3DataSource", {}).get("S3Uri", ""))
                  for c in found.get("InputDataConfig") or []}
        return RunRecord(
            f"training-job/{name}", name, "training-jobs", str(found.get("TrainingJobStatus", "")).lower(),
            _time(found.get("TrainingStartTime") or found.get("CreationTime")), _time(found.get("TrainingEndTime")),
            dict(found.get("HyperParameters") or {}), {"image": image} if image else {}, metrics,
            self._files(output, _folder("jobs", name)),
            extra=self._extra(inputs=inputs, unplotted=unplotted, failure=found.get("FailureReason")))

    def _component(self, experiment: str, name: str) -> RunRecord:
        found = self._describe("describe_trial_component", TrialComponentName=name)
        params = {k: v.get("NumberValue", v.get("StringValue")) for k, v in (found.get("Parameters") or {}).items()}
        values = {str(m["MetricName"]): [(int(m.get("Count") or 1), m.get("Last"), _time(m.get("TimeStamp")))]
                  for m in found.get("Metrics") or []}
        metrics, unplotted = series_of(values)
        summary = {str(m["MetricName"]): {k: m.get(k) for k in ("Min", "Max", "Avg", "Count") if m.get(k) is not None}
                   for m in found.get("Metrics") or []}
        return RunRecord(
            f"trial-component/{name}", name, experiment, str((found.get("Status") or {}).get("PrimaryStatus", "")).lower(),
            _time(found.get("StartTime")), _time(found.get("EndTime")), params, {}, metrics,
            extra=self._extra(metric_summary=summary, unplotted=unplotted))


class VertexSource(_Cloud):
    """Google Vertex AI: models, experiments and metrics."""

    PLATFORM = "vertex"
    SIGNED = "gs"
    ADDRESS = _VERTEX
    SUMMARY = "Google Vertex AI: models with versions and aliases, experiments"
    CHECKED_AGAINST = ("https://docs.cloud.google.com/vertex-ai/docs/reference/rest/v1/projects.locations.models",
                       "2026-12-28")
    MAPPING: ClassVar[tuple[Field, ...]] = (
        Field("model version", "run", "lossy", "one run per version"), Field("version aliases", "run.tags"),
        Field("model files", "files"), Field("container image", "run.tags"), Field("experiment run", "run"),
        Field("parameters and summary metrics", "run.params, run.metrics"),
        Field("metric time series", kind="not-mapped", note="kept in Vertex TensorBoard, which is not read"),
        Field("endpoints and pipelines", kind="not-mapped"),
    )

    def _client(self) -> Any:
        if self._http is None:
            self._http = self._web(f"https://{self.match[2]}-aiplatform.googleapis.com")
        return self._http

    def _get(self, path: str, field: str, **params: Any) -> Iterator[dict[str, Any]]:
        yield from _paged(lambda extra: self._client().json(f"v1/{path}", params={"pageSize": 100, **params, **extra}), field)

    def _runs(self, scope: Scope) -> Iterator[RunRecord]:
        parent = f"projects/{self.match[1]}/locations/{self.match[2]}"
        for model in self._get(f"{parent}/models", "models"):
            name = str(model["name"]).split("@")[0]
            display = str(model.get("displayName") or name.rsplit("/", 1)[-1])
            if scope.select and display not in scope.select:
                continue
            versions = self._get(f"{name}:listVersions", "models")
            for version in sorted(versions, key=lambda v: int(v.get("versionId") or 0)):
                yield self._version(display, name, version)
        store = f"{parent}/metadataStores/default/contexts"
        experiments = {str(c["name"]): str(c.get("displayName") or c["name"].rsplit("/", 1)[-1])
                       for c in self._get(store, "contexts", filter='schema_title="system.Experiment"')}
        for run in self._get(store, "contexts", filter='schema_title="system.ExperimentRun"'):
            record = self._experiment_run(run, experiments)
            if not scope.select or record.experiment in scope.select:
                yield record

    def holdings(self) -> Iterator[tuple[str, str]]:
        parent = f"projects/{self.match[1]}/locations/{self.match[2]}"
        for model in self._get(f"{parent}/models", "models"):
            yield "model", str(model.get("displayName") or str(model["name"]).split("@")[0].rsplit("/", 1)[-1])
        for found in self._get(f"{parent}/metadataStores/default/contexts", "contexts",
                               filter='schema_title="system.Experiment"'):
            yield "experiment", str(found.get("displayName") or str(found["name"]).rsplit("/", 1)[-1])

    def _version(self, display: str, name: str, version: dict[str, Any]) -> RunRecord:
        number = str(version.get("versionId", ""))
        address = str(version.get("artifactUri") or "")
        files = tuple(self.cloud.items(address, _folder("models", display, number), self.context, self.warnings)) \
            if address else ()
        image = str((version.get("containerSpec") or {}).get("imageUri") or "")
        tags = {"aliases": ",".join(version.get("versionAliases") or []), "image": image}
        return RunRecord(
            f"{name}@{number}", f"{display}/{number}", f"model:{display}", "ready",
            str(version.get("versionCreateTime") or version.get("createTime") or ""),
            tags={k: v for k, v in tags.items() if v}, artifacts=files,
            extra=self._extra(description=version.get("description"), labels=version.get("labels")))

    def _experiment_run(self, run: dict[str, Any], experiments: dict[str, str]) -> RunRecord:
        meta = run.get("metadata") or {}
        parents = run.get("parentContexts") or []
        experiment = next((experiments[p] for p in parents if p in experiments), "")
        created = str(run.get("createTime") or "")
        values = {str(k): [(0, v, created)] for k, v in (meta.get("_metrics") or {}).items()}
        metrics, unplotted = series_of(values)
        return RunRecord(
            str(run["name"]), str(run.get("displayName") or ""), experiment, str(meta.get("_state", "")).lower(), created,
            str(run.get("updateTime") or ""), dict(meta.get("_params") or {}),
            {str(k): str(v) for k, v in (run.get("labels") or {}).items()}, metrics, extra=self._extra(unplotted=unplotted))


class _Databricks(_Server):
    """Databricks' MLflow: artifacts come through signed addresses, and models may live in Unity Catalog."""

    def __init__(self, http: Http) -> None:
        super().__init__(http)
        self.roots: dict[str, str] = {}

    def runs(self, experiment: str) -> list[dict[str, Any]]:
        found = super().runs(experiment)
        self.roots.update({r["run_id"]: str(r["artifact_uri"]) for r in found})
        return found

    def open(self, key: str, offset: int) -> BinaryIO:
        _, run_id, path = key.split(":", 2)
        root = self.roots.get(run_id, "")
        if root.startswith("dbfs:/Volumes/"):
            return stream_of(self.http, "api/2.0/fs/files" + quote(f"{root[5:]}/{path}"), offset)
        answer = self.http.request("POST", "api/2.0/mlflow/artifacts/credentials-for-read",
                                   json={"run_id": run_id, "path": [path]})
        with answer:
            found = answer.json().get("credential_infos") or []
        if not found or not found[0].get("signed_uri"):
            raise NotFound(f"Databricks gave no address for {path}")
        headers = {str(h["name"]): str(h["value"]) for h in found[0].get("headers") or []}
        return stream_of(self.http, str(found[0]["signed_uri"]), offset, headers=headers)

    def versions(self) -> list[dict[str, Any]]:
        try:
            result = super().versions()
        except NotFound:  # a workspace whose models live only in Unity Catalog
            result = []
        catalog = "api/2.1/unity-catalog/models"
        for model in _paged(lambda extra: self.http.json(catalog, params={"max_results": 100, **extra}),
                            "registered_models", "next_page_token", "page_token"):
            full = str(model["full_name"])
            aliases: dict[str, list[str]] = {}
            detail = self.http.json(f"{catalog}/{quote(full)}", params={"include_aliases": "true"})
            for entry in detail.get("aliases") or []:
                aliases.setdefault(str(entry.get("version_num")), []).append(str(entry.get("alias_name")))
            address = f"{catalog}/{quote(full)}/versions"
            for version in _paged(lambda extra, at=address: self.http.json(at, params={"max_results": 1000, **extra}),
                                  "model_versions", "next_page_token", "page_token"):
                number = str(version.get("version", ""))
                result.append({"name": full, "version": number, "run_id": version.get("run_id", ""),
                               "aliases": sorted(aliases.get(number, []))})
        return sorted(result, key=lambda v: (v["name"], v["version"]))


class DatabricksSource(MlflowSource):
    """Databricks: MLflow runs, registered models and Unity Catalog."""

    TESTED = "recorded"
    SUMMARY = "Databricks: MLflow runs and artifacts, Unity Catalog models"
    CHECKED_AGAINST = ("https://docs.databricks.com/api/workspace/experiments/searchruns", "2026-12-28")

    def _choose(self, location: str) -> tuple[Any, str] | None:
        if not location.startswith("databricks+http"):
            return None
        connection = self.context.connection
        secret = connection.secret if connection else ""
        http = self.context.http or Http(
            location[len("databricks+"):], headers={"Authorization": f"Bearer {secret}"} if secret else {},
            allow_private=bool(connection) and connection.options.get("allow_private") == "true")  # type: ignore[union-attr]
        return _Databricks(http), location

    def detect(self, location: str) -> Detection | None:
        return Detection("databricks", location, needs_auth=True) if location.startswith("databricks+http") else None

    def inspect(self, location: str, scope: Scope) -> Inspection:
        return replace(super().inspect(location, scope), platform="databricks")


class AzureMlSource(_Cloud):
    """Azure Machine Learning: runs, models, data assets and environments."""

    PLATFORM = "azureml"
    ADDRESS = _AZURE
    LEVEL = 3
    SUMMARY = "Azure Machine Learning: MLflow runs, models, data versions and environments"
    CHECKED_AGAINST = ("https://learn.microsoft.com/en-us/rest/api/azureml/", "2026-12-28")
    MAPPING: ClassVar[tuple[Field, ...]] = (
        Field("MLflow runs", "run"), Field("run artifacts", "files"), Field("model versions", "run", "lossy", "one run each"),
        Field("data asset versions", "run", "lossy", "one run each"), Field("model and data files", "files"),
        Field("environments", "files", "lossy", "their definition as JSON"),
        Field("compute, endpoints and pipelines", kind="not-mapped"),
    )

    _runs_source: MlflowSource | None = None

    def _mlflow(self) -> MlflowSource:
        if self._runs_source is None:
            source = MlflowSource(self.context)
            source.store = _Server(self._web("https://" + self.match[0][len("azureml://"):].rstrip("/") + "/"))
            self._runs_source = source
        return self._runs_source

    def _open_location(self, location: str) -> str:
        self._runs_source, self._datastores = None, {}
        return super()._open_location(location)

    _datastores: dict[str, str]

    def _arm(self) -> Any:
        if self._http is None:
            self._http = self._web(_ARM)
        return self._http

    def _workspace(self, path: str) -> str:
        subscription, group, workspace = self.match[2], self.match[3], self.match[4]
        return (f"subscriptions/{subscription}/resourceGroups/{group}/providers/Microsoft.MachineLearningServices/"
                f"workspaces/{workspace}/{path}")

    def _listed(self, path: str) -> Iterator[dict[str, Any]]:
        def page(extra: dict[str, Any]) -> Any:
            address = extra.get("nextLink") or self._workspace(path)
            return self._arm().json(address, params=None if extra else {"api-version": _ARM_VERSION})
        yield from _paged(page, "value", "nextLink", "nextLink")

    def _address(self, uri: str) -> str:
        """A bucket address for what a model or data asset points to, else the address as it is."""
        found = re.search(r"/datastores/([\w-]+)/paths/(.+)$", uri) if uri.startswith("azureml://") else None
        if found:
            if found[1] not in self._datastores:
                body = self._arm().json(self._workspace(f"datastores/{found[1]}"), params={"api-version": _ARM_VERSION})
                self._datastores[found[1]] = str((body.get("properties") or {}).get("containerName") or "")
            container = self._datastores[found[1]]
            return f"az://{container}/{found[2]}" if container else uri
        parts = urlsplit(uri)
        if parts.scheme == "https" and parts.netloc.endswith(".blob.core.windows.net"):
            return f"az://{parts.path.lstrip('/')}"
        return uri

    def _files(self, uri: str, folder: str) -> tuple[FileItem, ...]:
        if not uri:
            return ()
        return tuple(self.cloud.items(self._address(uri), folder, self.context, self.warnings))

    def _assets(self, kind: str) -> Iterator[tuple[str, dict[str, Any]]]:
        for container in self._listed(kind):
            name = str(container["name"])
            for version in self._listed(f"{kind}/{name}/versions"):
                yield name, version

    def _runs(self, scope: Scope) -> Iterator[RunRecord]:
        yield from self._mlflow().runs(scope)
        for name, version in self._assets("models"):
            yield self._asset("model", name, version, "modelUri")
        for name, version in self._assets("data"):
            yield self._asset("data", name, version, "dataUri")
        for name, version in self._assets("environments"):
            number = str(version.get("name", ""))
            path = _folder("environments", name, number) + ".json"
            yield RunRecord(f"environment:{name}:{number}", f"{name}/{number}", f"environment:{name}", "ready",
                            str((version.get("systemData") or {}).get("createdAt", "")),
                            artifacts=(self.cloud.document(path, version.get("properties") or {}),))

    def _asset(self, kind: str, name: str, version: dict[str, Any], field: str) -> RunRecord:
        number = str(version.get("name", ""))
        properties = version.get("properties") or {}
        tags = {str(k): str(v) for k, v in (properties.get("tags") or {}).items()}
        return RunRecord(
            f"{kind}:{name}:{number}", f"{name}/{number}", f"{kind}:{name}",
            "archived" if properties.get("isArchived") else "ready",
            str((version.get("systemData") or {}).get("createdAt", "")), tags=tags,
            artifacts=self._files(str(properties.get(field) or ""), _folder(kind, name, number)),
            extra=self._extra(description=properties.get("description"), stage=properties.get("stage"),
                              job=properties.get("jobName"), type=properties.get("modelType") or properties.get("dataType"),
                              address=properties.get(field)))

    def open(self, item: FileItem, offset: int = 0) -> BinaryIO:
        if item.key.startswith(("cloud:", "document:")):
            return self.cloud.open(item, offset)
        return self._mlflow().open(item, offset)
