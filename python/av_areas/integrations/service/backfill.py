"""Commits a checkpoint or a tracked run that was made before av watched the training. `av import-*` and the framework
plugins both come here; a plugin passes its own reader and commit function."""
from __future__ import annotations

import importlib.util
import json
import shutil
from pathlib import Path

from av_core.errors import AVError
from av_engine.callsite import repository
from av_engine.exceptions import AetherVaultException

from .. import contracts

#: kind -> (modules of which one must be there, what the refusal says)
NEEDS = {
    "pytorch": (("torch",), "AetherVaultCheckpointer requires PyTorch. "
                            "Install it with `pip install aether-vault[pytorch]`."),
    "lightning": (("lightning", "pytorch_lightning"), "AetherVaultCallback requires PyTorch Lightning. "
                                                      "Install it with `pip install aether-vault[lightning]`."),
    "transformers": (("transformers",), "AetherVaultTrainerCallback requires HuggingFace Transformers. "
                                        "Install it with `pip install aether-vault[transformers]`."),
    "mlflow": (("mlflow",), "import_run requires MLflow. Install it with `pip install aether-vault[mlflow]`."),
}


def repository_above(start: Path) -> Path:
    """The repository around `start`, so an import works from any working directory."""
    start = start.resolve()
    for parent in [start, *start.parents]:
        if (parent / ".av").is_dir():
            return parent
    raise AetherVaultException(f"Not an Aether-Vault repository (or any of the parent directories of {start}).")


def commit(repo_root: Path, paths: list[str], message: str, tags: tuple = (), metrics: dict | None = None,
           run_id: str | None = None) -> str | None:
    """Commits exactly `paths` and leaves other staged work alone; None when nothing changed."""
    from av_engine.treecommit import commit_scoped_paths

    return commit_scoped_paths(repo_root, paths, message, tags=tuple(tags), metrics=dict(metrics or {}), run_id=run_id)


def numeric(metrics: dict | None) -> dict:
    """0-dim tensors unwrapped, everything that is not a number dropped."""
    unwrapped = {k: (v.item() if hasattr(v, "item") else v) for k, v in (metrics or {}).items()}
    return {k: v for k, v in unwrapped.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}


def _torch_payload(path: str):
    import torch

    try:
        return torch.load(path, map_location="cpu", weights_only=True)
    except Exception:  # a checkpoint may hold any picklable beside its weights
        return torch.load(path, map_location="cpu", weights_only=False)


def _commit_checkpoint(kind: str, label: str, path: str, repo_root: Path, tag: str | None, metrics: dict,
                       committer) -> str | None:
    tags = (f"{kind}-import", *([tag] if tag else []))
    return (committer or commit)(repo_root, [path], f"Imported {label} checkpoint {Path(path).name}", tags=tags,
                                 metrics=metrics)


def pytorch_checkpoint(path: str, repo_root: Path | None = None, tag: str | None = None, metrics: dict | None = None,
                       *, read=None, committer=None) -> str | None:
    path = str(path)
    root = repo_root if repo_root is not None else repository_above(Path(path).parent)
    if metrics is None:
        try:
            loaded = (read or _torch_payload)(path)
            raw = loaded.get("metrics") or loaded.get("callback_metrics", {})
            metrics = numeric(raw) if isinstance(raw, dict) else {}
        except Exception:
            metrics = {}
    return _commit_checkpoint("pytorch", "PyTorch", path, root, tag, metrics, committer)


def lightning_checkpoint(path: str, repo_root: Path | None = None, tag: str | None = None,
                         metrics: dict | None = None, *, committer=None) -> str | None:
    """Without `metrics`, the checkpoint's `callback_metrics` are taken; its layout differs between versions."""
    path = str(path)
    root = repo_root if repo_root is not None else repository_above(Path(path).parent)
    if metrics is None:
        try:
            import torch

            loaded = torch.load(path, map_location="cpu", weights_only=False)
            raw = loaded.get("callback_metrics", {}) if isinstance(loaded, dict) else {}
            metrics = {k: v.item() if hasattr(v, "item") else v for k, v in raw.items()}
        except Exception:
            metrics = {}
    return _commit_checkpoint("lightning", "Lightning", path, root, tag, metrics, committer)


def transformers_checkpoint(folder: str, repo_root: Path | None = None, tag: str | None = None, *,
                            committer=None) -> str | None:
    """The metrics are the last numeric entry of the folder's `trainer_state.json`."""
    folder = str(folder)
    root = repo_root if repo_root is not None else repository_above(Path(folder))
    metrics: dict = {}
    state = Path(folder) / "trainer_state.json"
    if state.is_file():
        try:
            for entry in reversed(json.loads(state.read_text()).get("log_history", [])):
                found = {k: v for k, v in entry.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
                if found:
                    metrics = found
                    break
        except Exception:
            metrics = {}
    return _commit_checkpoint("transformers", "Transformers", folder, root, tag, metrics, committer)


def mlflow_run(run_id: str, repo_root: Path, tracking_uri: str | None = None, tag: str | None = None, *,
               client=None, committer=None) -> str | None:
    """Downloads the run's artifacts into `mlflow_imports/<run>` of the repository and commits them with its numbers;
    its string parameters become tags."""
    root = Path(repo_root)
    if client is None:
        from mlflow.tracking import MlflowClient

        client = MlflowClient(tracking_uri=tracking_uri)
    run = client.get_run(run_id)
    # download_artifacts raises its own error for a run without artifacts, so ask first
    if not client.list_artifacts(run_id):
        raise AetherVaultException(f"MLflow run {run_id} has no artifacts to import.")
    target = root / "mlflow_imports" / run_id
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    local = client.download_artifacts(run_id, ".", dst_path=str(target))
    artifacts = [str(p) for p in Path(local).rglob("*") if p.is_file()]
    if not artifacts:
        raise AetherVaultException(f"MLflow run {run_id} has no artifacts to import.")
    tags = ["mlflow-import"] + [f"{k}={v}" for k, v in run.data.params.items() if isinstance(v, str)]
    if tag:
        tags.append(tag)
    return (committer or commit)(root, artifacts, f"Imported MLflow run {run_id}", tags=tuple(tags),
                                 metrics=dict(run.data.metrics))


def _require(kind: str) -> None:
    modules, message = NEEDS[kind]
    if not any(importlib.util.find_spec(name) for name in modules):
        raise AVError("validation", message)


def import_checkpoint(request: contracts.ImportCheckpoint, context) -> dict:
    root = repository(context)
    _require(request.kind)
    take = {"pytorch": pytorch_checkpoint, "lightning": lightning_checkpoint,
            "transformers": transformers_checkpoint}[request.kind]
    return {"commit": take(request.path, repo_root=root, tag=request.tag)}


def import_run(request: contracts.ImportRun, context) -> dict:
    root = repository(context)
    _require("mlflow")
    return {"commit": mlflow_run(request.run_id, root, request.tracking_uri, request.tag)}
