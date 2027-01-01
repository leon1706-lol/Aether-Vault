"""Writes a repository out to a bucket, the Hugging Face Hub, MLflow or an OCI registry. Each refuses a target that
already holds something unless told to overwrite. The repository is only read.

Checked against, 2026-12-29: https://huggingface.co/docs/huggingface_hub/package_reference/hf_api,
https://mlflow.org/docs/latest/api_reference/python_api/mlflow.client.html,
https://github.com/opencontainers/distribution-spec/blob/main/spec.md"""
from __future__ import annotations

import datetime as _dt
import hashlib
import io
import json
import re
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import quote

from av_engine import pathsafe
from av_engine import refs
from av_integrations import remotes_io
from av_engine import objects, staging
from av_plugin_sdk.context import Connection, Context
from av_plugin_sdk.errors import NotFound

from ..adapters.oci import OciSource
from .export import MANIFEST, SUMS, _load, history
from .state import MigrationError

#: what each destination has no place for
NOT_CARRIED = {
    "s3": ("history", "other branches and tags", "authors and messages", "metrics", "runs",
           "comments, reviews and permissions"),
    "huggingface": ("other branches", "both sides of a merge", "authors (commits are the signed-in account's)",
                    "metrics", "runs", "comments, reviews and permissions"),
    "mlflow": ("branches as branches", "files that were deleted", "runs", "comments, reviews and permissions"),
    "oci": ("history", "other branches and tags", "authors and messages", "metrics", "runs",
            "comments, reviews and permissions"),
}
NOT_CARRIED["azure"] = NOT_CARRIED["gcs"] = NOT_CARRIED["s3"]
_SCHEMES = {"s3": "s3://", "azure": "az://", "gcs": "gs://"}
_OCI = re.compile(r"(?:oci://)?([^/\s]+)/([a-z0-9]+(?:[._/-][a-z0-9]+)*)(?::([\w][\w.-]{0,127}))?\Z")
_HF = re.compile(r"(?:hf://)?((?:datasets|spaces)/)?([\w.-]+/[\w.-]+)\Z")
_MANIFEST_TYPE = "application/vnd.oci.image.manifest.v1+json"
_EMPTY_TYPE = "application/vnd.oci.empty.v1+json"


def _version(repo_root: Path, ref: str) -> tuple[str, dict[str, Any]]:
    commit = refs.resolve_rev(repo_root, ref)
    data = _load(repo_root, commit)
    pathsafe.validate_tree_paths(data["tree"])
    return commit, data


def _chain(repo_root: Path, ref: str) -> list[tuple[str, dict[str, Any]]]:
    """The first-parent history of `ref`, oldest first."""
    chain = [_version(repo_root, ref)]
    while chain[-1][1].get("parents"):
        parent = chain[-1][1]["parents"][0]
        chain.append((parent, _load(repo_root, parent)))
    return chain[::-1]


def _changed(data: dict[str, Any], before: dict[str, Any]) -> list[str]:
    return sorted(p for p, e in data["tree"].items() if before.get("tree", {}).get(p, {}).get("hash") != e["hash"])


def _fetched(repo_root: Path, tree: dict[str, Any], paths: list[str], scratch: Path) -> Iterator[tuple[str, Path]]:
    """One file at a time, removed again once it was used, so that the disk holds only one."""
    for path in paths:
        local = objects.read_committed_to_temp(repo_root, path, tree[path], scratch)
        yield path, local
        local.unlink(missing_ok=True)


def plan(kind: str, repo_root: Path, dest: str, *, ref: str = "HEAD") -> dict[str, Any]:
    """What would be written and what cannot be carried over, without contacting the target."""
    if kind not in NOT_CARRIED:
        raise MigrationError(f"'{kind}' is not a destination")
    if kind in _SCHEMES and not dest.startswith(_SCHEMES[kind]):
        raise MigrationError(f"a {kind} destination is written {_SCHEMES[kind]}NAME/PREFIX")
    if kind == "oci" and not _OCI.match(dest):
        raise MigrationError("an OCI destination is written HOST/NAME:TAG")
    if kind == "huggingface" and not _HF.match(dest):
        raise MigrationError("a Hugging Face destination is written ORG/NAME, datasets/ORG/NAME or spaces/ORG/NAME")
    if not history(repo_root)[0]:
        raise MigrationError("there is no commit to export")
    commits = len(_chain(repo_root, ref)) if kind in ("huggingface", "mlflow") else 1
    return {"to": kind, "destination": dest, "commits": commits, "not_carried": list(NOT_CARRIED[kind])}


def to_storage(kind: str, repo_root: Path, dest: str, *, ref: str = "HEAD", overwrite: bool = False,
               allow_private: bool = False) -> dict[str, Any]:
    """One version as objects below a prefix, with a list of them and their SHA-256."""
    summary = plan(kind, repo_root, dest, ref=ref)
    commit, data = _version(repo_root, ref)
    tree = data["tree"]
    clash = sorted({MANIFEST, SUMS} & set(tree))
    if clash:
        raise MigrationError(f"the version holds a file named {clash[0]}, which the export writes itself")
    try:
        target = remotes_io.open_source(dest, allow_private)
        if not overwrite and next(iter(target.entries()), None) is not None:
            raise MigrationError(f"{dest} is not empty; use --overwrite to write into it")

        def put(path: str, local: Path) -> None:
            current = target.stat(path) if overwrite else None
            target.put(path, local, current.version if current else None)

        files = []
        with tempfile.TemporaryDirectory(prefix="av-export-") as scratch:
            for path, local in _fetched(repo_root, tree, sorted(tree), Path(scratch)):
                put(path, local)
                files.append({"path": path, "size": tree[path].get("size", 0), "sha256": tree[path]["hash"]})
            record = {"export_version": 1, "commit": commit, "files": files}
            for name, text in ((MANIFEST, json.dumps(record, indent=1) + "\n"),
                               (SUMS, "".join(f"{f['sha256']}  {f['path']}\n" for f in files))):
                (Path(scratch) / name).write_bytes(text.encode())
                put(name, Path(scratch) / name)
    except remotes_io.SourceError as error:
        raise MigrationError(str(error)) from error
    return {**summary, "commit": commit, "files": len(files), "bytes": sum(f["size"] for f in files)}


def to_huggingface(repo_root: Path, dest: str, *, ref: str = "HEAD", overwrite: bool = False,
                   token: str | None = None, api: Any = None) -> dict[str, Any]:
    """The first-parent history of `ref`, one Hub commit per commit, into a private repository."""
    summary = plan("huggingface", repo_root, dest, ref=ref)
    try:
        from huggingface_hub import CommitOperationAdd, CommitOperationDelete, HfApi
    except ImportError as error:  # pragma: no cover - the test environment has it
        raise MigrationError("an export to Hugging Face needs `pip install huggingface_hub`") from error
    match = _HF.match(dest)
    assert match is not None
    repo_type, repo_id = (match[1] or "model/").rstrip("/").rstrip("s"), match[2]
    api = api or HfApi(token=token)
    chain = _chain(repo_root, ref)
    _order, _commits, branches, tags = history(repo_root)
    if api.repo_exists(repo_id, repo_type=repo_type) and not overwrite:
        raise MigrationError(f"{repo_id} exists on the Hub; use --overwrite to add to it")
    api.create_repo(repo_id, repo_type=repo_type, private=True, exist_ok=overwrite)
    made: dict[str, str] = {}
    previous: dict[str, Any] = {}
    with tempfile.TemporaryDirectory(prefix="av-export-") as scratch:
        for commit, data in chain:
            tree = data["tree"]
            changed = _changed(data, previous)
            local = [(p, objects.read_committed_to_temp(repo_root, p, tree[p], Path(scratch))) for p in changed]
            operations: list[Any] = [CommitOperationAdd(path_in_repo=p, path_or_fileobj=str(f)) for p, f in local]
            operations += [CommitOperationDelete(path_in_repo=p) for p in sorted(set(previous.get("tree", {})) - set(tree))]
            previous = data
            if operations:
                lines = str(data.get("message", "")).split("\n", 1)
                done = api.create_commit(
                    repo_id, operations, repo_type=repo_type, commit_message=lines[0] or "(no message)",
                    commit_description=f"{lines[1] if len(lines) > 1 else ''}\n\nAether-Vault commit {commit}, "
                                       f"by {data.get('author', 'unknown')}, {data.get('timestamp', '')}".strip())
                made[commit] = done.oid
            elif made:  # a commit without changed files (a merge) stands for the one before it
                made[commit] = made[list(made)[-1]]
            for _path, file in local:
                file.unlink(missing_ok=True)
    carried = sorted(name for name, commit in tags.items() if commit in made)
    for name in carried:
        api.create_tag(repo_id, tag=name, revision=made[tags[name]], repo_type=repo_type, exist_ok=overwrite)
    head = chain[-1][0]
    return {**summary, "repository": repo_id, "tags": carried, "tags_left_out": sorted(set(tags) - set(carried)),
            "branches_left_out": sorted(n for n, tip in branches.items() if tip != head)}


def _metrics(data: dict[str, Any]) -> dict[str, float]:
    found = data.get("metrics") or {}
    return {re.sub(r"[^\w\-. /]", "_", str(k)): float(v) for k, v in found.items()
            if isinstance(v, (int, float)) and not isinstance(v, bool)}


def to_mlflow(repo_root: Path, uri: str, experiment: str, *, ref: str = "HEAD", overwrite: bool = False,
              client: Any = None) -> dict[str, Any]:
    """One run per commit of `ref`'s history: its metrics, its labels and the files it changed."""
    summary = plan("mlflow", repo_root, uri, ref=ref)
    if client is None:
        try:
            from mlflow.tracking import MlflowClient
        except ImportError as error:  # pragma: no cover - the test environment has it
            raise MigrationError("an export to MLflow needs `pip install mlflow`") from error
        client = MlflowClient(uri)
    found = client.get_experiment_by_name(experiment)
    if found is not None and not overwrite and client.search_runs([found.experiment_id], max_results=1):
        raise MigrationError(f"the experiment {experiment} already holds runs; use --overwrite to add to it")
    location = None
    if uri.startswith("sqlite:///"):  # otherwise MLflow puts the files into the folder av happens to run in
        location = (Path(uri[len("sqlite:///"):]).resolve().parent / "mlartifacts").as_uri()
    experiment_id = found.experiment_id if found else client.create_experiment(experiment, artifact_location=location)
    previous: dict[str, Any] = {}
    chain = _chain(repo_root, ref)
    files = 0
    with tempfile.TemporaryDirectory(prefix="av-export-") as scratch:
        for commit, data in chain:
            time = int(_dt.datetime.fromisoformat(str(data["timestamp"]).replace("Z", "+00:00")).timestamp() * 1000)
            tags = {"av.commit": commit, "av.parents": ",".join(data.get("parents") or []),
                    "av.author": str(data.get("author", "")), "mlflow.note.content": str(data.get("message", "")),
                    "mlflow.runName": str(data.get("message", "")).split("\n")[0][:200] or commit[:12]}
            run = client.create_run(experiment_id, start_time=time, tags=tags).info.run_id
            for name, value in _metrics(data).items():
                client.log_metric(run, name, value, timestamp=time)
            for path, local in _fetched(repo_root, data["tree"], _changed(data, previous), Path(scratch)):
                client.log_artifact(run, str(local), artifact_path=path.rpartition("/")[0] or None)
                files += 1
            client.set_terminated(run, end_time=time)
            previous = data
    return {**summary, "experiment": experiment, "runs": len(chain), "files": files}


def _upload(http: Any, name: str, content: bytes | Path) -> dict[str, Any]:
    """Stores one blob unless the registry has it; returns its descriptor."""
    if isinstance(content, Path):
        digest, size = staging.hash_file_safe(str(content)), content.stat().st_size
    else:
        digest, size = hashlib.sha256(content).hexdigest(), len(content)
    address = f"sha256:{digest}"
    try:
        http.request("HEAD", f"v2/{name}/blobs/{address}").close()
    except NotFound:
        with http.request("POST", f"v2/{name}/blobs/uploads/") as started:
            where = started.headers.get("Location", "")
        if not where:
            raise MigrationError("the registry names no upload address") from None
        url = f"{where}{'&' if '?' in where else '?'}digest={quote(address)}"
        with (open(content, "rb") if isinstance(content, Path) else io.BytesIO(content)) as body:
            http.request("PUT", url, data=body, headers={"Content-Type": "application/octet-stream",
                                                         "Content-Length": str(size)}).close()
    return {"digest": address, "size": size}


def to_oci(repo_root: Path, dest: str, *, ref: str = "HEAD", overwrite: bool = False,
           connection: Connection | None = None, http: Any = None) -> dict[str, Any]:
    """One version as an OCI artifact: a layer per file, named by its path."""
    summary = plan("oci", repo_root, dest, ref=ref)
    commit, data = _version(repo_root, ref)
    match = _OCI.match(dest)
    assert match is not None
    host, name, tag = match[1], match[2], match[3] or "latest"
    registry = OciSource(Context(adapter="oci", connection=connection, http=http))
    registry.host, registry.name = host, name
    http = registry._client()
    if not overwrite:
        try:
            http.request("HEAD", f"v2/{name}/manifests/{tag}", headers={"Accept": _MANIFEST_TYPE}).close()
        except NotFound:
            pass
        else:
            raise MigrationError(f"{host}/{name}:{tag} exists; use --overwrite to move the tag")
    tree = data["tree"]
    layers = []
    with tempfile.TemporaryDirectory(prefix="av-export-") as scratch:
        for path, local in _fetched(repo_root, tree, sorted(tree), Path(scratch)):
            layers.append({"mediaType": "application/octet-stream", **_upload(http, name, local),
                           "annotations": {"org.opencontainers.image.title": path}})
    manifest = {"schemaVersion": 2, "mediaType": _MANIFEST_TYPE,
                "artifactType": "application/vnd.aether-vault.version.v1",
                "config": {"mediaType": _EMPTY_TYPE, **_upload(http, name, b"{}")}, "layers": layers,
                "annotations": {"org.opencontainers.image.created": str(data.get("timestamp", "")),
                                "org.opencontainers.image.revision": commit}}
    body = json.dumps(manifest, sort_keys=True).encode()
    http.request("PUT", f"v2/{name}/manifests/{tag}", data=body, headers={"Content-Type": _MANIFEST_TYPE}).close()
    return {**summary, "destination": f"{host}/{name}:{tag}", "commit": commit, "files": len(layers),
            "digest": f"sha256:{hashlib.sha256(body).hexdigest()}"}
