"""What an organisation holds at a service, one row per thing that can be moved. Reading only.

Checked 2026-12-29: docs.github.com/en/rest/repos/repos, docs.gitlab.com/api/groups, mlflow.org REST API
(experiments/search), clear.ml projects reference; `huggingface_hub.HfApi.list_models` and `wandb.Api.projects`."""
from __future__ import annotations

import base64
import os
from collections.abc import Callable, Iterator
from typing import Any
from urllib.parse import quote, urlsplit

from av_plugin_sdk.errors import NotFound, Unsupported

from ..core.http import Http

MOST = 10_000


class Target:
    """A connection's address and secret for one service; the secret is asked for with the host it goes to."""

    def __init__(self, url: str = "", secret: Callable[[str], str] = lambda host: "", allow_private: bool = False,
                 http: Callable[..., Any] = Http) -> None:
        self.url, self.secret, self.allow_private, self.http = url, secret, allow_private, http

    def client(self, default: str, header: str = "Authorization", form: str = "Bearer {}") -> Any:
        base = self.url or default
        secret = self.secret(urlsplit(base).hostname or "")
        return self.http(base, headers={header: form.format(secret)} if secret else {}, allow_private=self.allow_private)


def _row(source: str, name: str, kind: str, size: int | None = None, **more: Any) -> dict[str, Any]:
    return {"source": source, "name": name, "kind": kind, "bytes": size, **more}


def _all(rows: Iterator[dict[str, Any]]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for row in rows:
        if len(found) >= MOST:
            raise Unsupported(f"more than {MOST} entries; discover a smaller group")
        found.append(row)
    return found


def _github(name: str, target: Target) -> Iterator[dict[str, Any]]:
    client = target.client("https://api.github.com")
    try:
        pages = client.pages(f"orgs/{quote(name)}/repos", params={"per_page": 100})
        first = next(pages, None)
    except NotFound:  # not an organisation: a person
        pages = client.pages(f"users/{quote(name)}/repos", params={"per_page": 100})
        first = next(pages, None)
    while first is not None:
        for repo in first:
            yield _row(repo["clone_url"], repo["full_name"], "git", int(repo.get("size") or 0) * 1024,
                       archived=bool(repo.get("archived")))
        first = next(pages, None)


def _gitlab(name: str, target: Target) -> Iterator[dict[str, Any]]:
    client = target.client("https://gitlab.com", "PRIVATE-TOKEN", "{}")
    path = f"api/v4/groups/{quote(name, safe='')}/projects"
    for page in client.pages(path, params={"per_page": 100, "include_subgroups": "true"}):
        for project in page:
            yield _row(project["http_url_to_repo"], project["path_with_namespace"], "git",
                       archived=bool(project.get("archived")))


def _huggingface(name: str, target: Target) -> Iterator[dict[str, Any]]:
    client = target.client("https://huggingface.co")
    for kind in ("models", "datasets", "spaces"):
        prefix = "" if kind == "models" else f"{kind}/"
        for page in client.pages(f"api/{kind}", params={"author": name, "limit": 100}):
            for item in page:
                yield _row(f"hf://{prefix}{item['id']}", item["id"], kind[:-1])


def _mlflow(address: str, target: Target) -> Iterator[dict[str, Any]]:
    url = target.url or address[len("mlflow+"):]
    client = Target(url, target.secret, target.allow_private, target.http).client(url)
    body: dict[str, Any] = {"max_results": 1000}
    seen: set[str] = set()
    while True:
        answer = client.request("POST", "api/2.0/mlflow/experiments/search", json=body).json()
        for found in answer.get("experiments") or []:
            yield _row(f"mlflow+{url}", found["name"], "experiment", select=found["name"])
        token = answer.get("next_page_token")
        if not token or token in seen:
            return
        seen.add(token)
        body["page_token"] = token


def _clearml(_name: str, target: Target) -> Iterator[dict[str, Any]]:
    if not target.url:
        raise Unsupported("ClearML needs a connection with the API server's address and access-key:secret-key")
    secret = target.secret(urlsplit(target.url).hostname or "")
    client = target.http(target.url, headers={"Authorization": "Basic " + base64.b64encode(secret.encode()).decode()},
                         allow_private=target.allow_private)
    page, size = 0, 500
    while True:
        answer = client.request("POST", "projects.get_all",
                                json={"page": page, "page_size": size, "order_by": ["name"]}).json()
        projects = (answer.get("data") or answer).get("projects") or []
        for project in projects:
            yield _row(f"clearml://{project['name']}", project["name"], "project")
        if len(projects) < size:
            return
        page += 1


def _wandb(name: str, target: Target) -> Iterator[dict[str, Any]]:
    try:
        import wandb  # type: ignore[import-not-found]
    except ImportError as error:
        raise Unsupported('listing W&B needs the `wandb` package '
                          '(`pip install "aether-vault-lite[migrate-wandb]"`)') from error
    secret = target.secret(urlsplit(target.url).hostname or "api.wandb.ai")
    options: dict[str, Any] = {"api_key": secret} if secret else {}
    if target.url:
        options["overrides"] = {"base_url": target.url}
    for project in wandb.Api(**options).projects(name):
        yield _row(f"wandb://{name}/{project.name}", project.name, "project")


def _bucket(address: str, target: Target) -> Iterator[dict[str, Any]]:
    """The top folders of a bucket or container, with their sizes."""
    from av_integrations import remotes_io

    scheme = urlsplit(address).scheme
    environment = dict(os.environ)
    secret = target.secret("")
    if secret:
        environment[{"s3": "AWS_SECRET_ACCESS_KEY", "az": "AZURE_STORAGE_CONNECTION_STRING",
                     "gs": "GOOGLE_OAUTH_ACCESS_TOKEN"}[scheme]] = secret
    try:
        sizes: dict[str, int] = {}
        for entry in remotes_io.open_source(address, target.allow_private, environment).entries():
            top, slash, _rest = entry.path.partition("/")
            key = top + slash
            sizes[key] = sizes.get(key, 0) + entry.size
    except remotes_io.SourceError as error:
        raise Unsupported(str(error)) from error
    for key, size in sorted(sizes.items()):
        yield _row(f"{address.rstrip('/')}/{key}", key, "folder" if key.endswith("/") else "file", size)


def _cloud(address: str, target: Target) -> Iterator[dict[str, Any]]:
    """Amazon SageMaker and Google Vertex AI, through their adapters. `select` narrows a job to one row."""
    from av_plugin_sdk.context import Connection, Context

    from ..adapters.cloudml import SageMakerSource, VertexSource

    platform = address.partition(":")[0]
    options = {"allow_private": "true"} if target.allow_private else {}
    secret = target.secret(urlsplit(target.url).hostname or "")
    source: Any = (SageMakerSource if platform == "sagemaker" else VertexSource)(
        Context(connection=Connection("discover", platform, target.url, secret, options)))
    source._open_location(address)
    for kind, name in source.holdings():
        yield _row(address, name, kind, select=name)


def _workspace(address: str, target: Target) -> Iterator[dict[str, Any]]:
    """Databricks and Azure Machine Learning: the whole workspace, then its MLflow experiments."""
    url = address[len("databricks+"):] if address.startswith("databricks+") else "https://" + address[len("azureml://"):]
    yield _row(address, address.rstrip("/").rsplit("/", 1)[-1], "workspace")
    for row in _mlflow("mlflow+" + url, target):
        yield {**row, "source": address}


_NAMED = {"github": _github, "gitlab": _gitlab, "huggingface": _huggingface, "wandb": _wandb}


def discover(address: str, target: Target) -> list[dict[str, Any]]:
    """Rows of `{source, name, kind, bytes}`; `source` is what a migration job takes."""
    if address.startswith(("s3://", "az://", "gs://")):
        return _all(_bucket(address, target))
    if address.startswith(("sagemaker://", "vertex://")):
        return _all(_cloud(address, target))
    if address.startswith(("databricks+https://", "databricks+http://", "azureml://")):
        return _all(_workspace(address, target))
    if address.startswith(("mlflow+http://", "mlflow+https://")):
        return _all(_mlflow(address, target))
    service, _, name = address.partition(":")
    if service == "clearml":
        return _all(_clearml(name, target))
    if service not in _NAMED or not name.strip("/"):
        raise Unsupported("discover takes github:ORG, gitlab:GROUP, huggingface:AUTHOR, wandb:ENTITY, clearml:, "
                          "mlflow+http(s)://SERVER, sagemaker://REGION, vertex://PROJECT/LOCATION, "
                          "databricks+https://HOST, azureml://... or a bucket address")
    return _all(_NAMED[service](name.strip("/"), target))
