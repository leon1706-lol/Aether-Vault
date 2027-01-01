"""Shared helpers for framework plugins (Lightning, Transformers, MLflow). Plugins call
`core.commit_scoped_paths()`/`core.flush_pending_push()` directly, the same internal
seams `av_sdk.Repo` uses -- no chdir, no CLI hop.
"""
import shutil
from pathlib import Path
from typing import Any

from av_engine.exceptions import AetherVaultException


def require_main(what: str) -> None:
    """Plugins that commit by themselves belong to AV Main; `av import-*` works in both editions."""
    from av_engine import editions

    if editions.is_lite():
        raise AetherVaultException(editions.requirement_message(what))


def missing(plugin: str, library: str, extra: str) -> ImportError:
    return ImportError(f"{plugin} requires {library}. Install it with `pip install aether-vault[{extra}]`.")


def numbers(values: Any) -> dict:
    """The numeric entries of a mapping, as plain floats or ints (tensors and NumPy scalars included)."""
    out = {}
    for name, value in dict(values or {}).items():
        if hasattr(value, "item"):
            try:
                value = value.item()
            except (TypeError, ValueError):
                continue  # an array of many values is not a metric
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value == value:
            out[str(name)] = value
    return out


def resolve_repo_root(start: Path) -> Path:
    """Walks upward from `start` looking for a `.av` directory.

    Mirrors `find_repo_root()` in av_engine/repo.py, but takes an explicit start
    path so plugins work regardless of the training script's cwd.
    """
    start = start.resolve()
    for parent in [start] + list(start.parents):
        if (parent / ".av").is_dir():
            return parent
    raise AetherVaultException(
        f"Not an Aether-Vault repository (or any of the parent directories of {start})."
    )


def push_pending(repo_root: Path) -> dict:
    """Drains `.av/pending_push` via `core.flush_pending_push()` -- the training-end
    flush every plugin callback calls."""
    from av_engine.client import VaultClient
    from av_engine.pending import flush_pending_push, load_pending_push
    from av_engine.repo import resolve_remote

    client = VaultClient(*resolve_remote(repo_root))
    pending = load_pending_push(repo_root)
    if not pending:
        return {"drained": 0, "still_queued": 0}
    still = flush_pending_push(repo_root, client)
    return {"drained": len(pending) - len(still), "still_queued": len(still)}


def filter_existing_files(paths: list[str]) -> list[str]:
    """Keeps only paths that currently exist on disk. Lightning invokes
    on_save_checkpoint BEFORE the checkpoint file is written, so a resolved path can
    legitimately not exist yet -- skip it here and let the next save event pick it up."""
    return [p for p in paths if Path(p).is_file()]


class TrainingPlugin:
    """What the training callbacks share. `_setup` instead of `__init__`, which belongs to the framework."""

    tag: str | None = None
    dataset_paths: list[str] | None = None

    def _setup(self, what: str, tag: str | None = None, dataset_paths: str | list[str] | None = None) -> None:
        require_main(what)
        self.tag = tag
        self.dataset_paths = [dataset_paths] if isinstance(dataset_paths, str) else dataset_paths

    def _commit_datasets(self, root: Path | None = None) -> None:
        """Called once when training starts; scoped, so unrelated staged files stay out of the tree."""
        if self.dataset_paths:
            root = root or resolve_repo_root(Path(self.dataset_paths[0]).parent)
            commit_scoped(root, list(self.dataset_paths), f"datasets for {self.tag or 'run'}", tags=("dataset",))

    def _commit_checkpoint(self, root: Path, paths: list, message: str, metrics: dict | None = None) -> str | None:
        return commit_scoped(root, [str(p) for p in paths], message, tags=(self.tag,) if self.tag else (),
                             metrics=metrics)


class GpuSaver:
    """Saves a model from the graphics card into `path` of its repository (needs AV Driver). Training waits only while the
    values are copied; the file is written and committed in the background through `commit_scoped()`."""

    def __init__(self, path: str, on_busy: str = "wait", tags: tuple = ()) -> None:
        require_main("Saving from the graphics card")
        try:
            from av_driver.accel.saving import Saver
        except ImportError as exc:
            raise ImportError('Saving from the graphics card needs AV Driver: pip install "aether-vault-lite[driver]"') from exc
        self.target = Path(path).resolve()
        self.root = resolve_repo_root(self.target.parent)
        self.tags = tags
        self._metrics: dict[str, dict] = {}
        self.saver = Saver(str(self.root), self.target.relative_to(self.root).as_posix(), "HEAD", on_busy=on_busy,
                           commit=self._commit)

    def _commit(self, written: Path, message: str) -> str:
        from av_sdk import storage

        self.target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(written), self.target)
        done = commit_scoped(self.root, [str(self.target)], message, tags=self.tags, metrics=self._metrics.pop(message, None))
        return done or storage.open_repository(self.root).resolve("HEAD").commit  # unchanged values: the commit they are in

    def save(self, state: Any, message: str, metrics: dict | None = None) -> Any:
        self._metrics[message] = dict(metrics or {})
        return self.saver.save(state, message)

    def finish(self) -> None:
        """Waits for the last save, reports what went wrong with it, and sends what is queued."""
        self.saver.wait()
        push_pending(self.root)


def commit_scoped(
    repo_root: Path,
    paths: list[str],
    message: str,
    tags: tuple = (),
    metrics: dict | None = None,
    run_id: str | None = None,
) -> str | None:
    """Stages `paths` and commits ONLY them, leaving unrelated staged work alone. Thin
    delegation to `av_cli.core.commit_scoped_paths()` -- see that function's docstring
    for the scoping contract. Returns the commit hash, or None when nothing changed."""
    from av_engine.treecommit import commit_scoped_paths

    return commit_scoped_paths(repo_root, paths, message, tags=tuple(tags),
                               metrics=dict(metrics or {}), run_id=run_id)


def commit_outputs(paths: Any, message: str, *, repo: str | Path | None = None, tags: tuple = (),
                   metrics: dict | None = None, run_id: str | None = None) -> str | None:
    """What a workflow step wrote, as one commit: the step of every workflow plugin."""
    listed = [str(paths)] if isinstance(paths, (str, Path)) else [str(p) for p in paths]
    if not listed:
        return None
    root = resolve_repo_root(Path(repo) if repo else Path(listed[0]).resolve().parent)
    listed = [p if Path(p).is_absolute() else str(root / p) for p in listed]
    done = commit_scoped(root, listed, message, tags=tags, metrics=metrics, run_id=run_id)
    push_pending(root)
    return done
