"""Use an experiment tracker and AV side by side: `link_run()` writes the AV commit into the tracker's active run, and
returns the tags that name that run, for the next commit.

    from av_plugins.trackers import link_run
    tags = link_run(commit=commit_hash)        # MLflow, W&B, Comet or ClearML, whichever has an active run
"""
import sys
from pathlib import Path

from ._shared import require_main, resolve_repo_root

KEY = "aether_vault.commit"


def _mlflow(module, commit: str):
    run = module.active_run()
    if run is None:
        return None
    module.set_tag(KEY, commit)
    return f"mlflow-run:{run.info.run_id}"


def _wandb(module, commit: str):
    run = module.run
    if run is None:
        return None
    run.summary[KEY] = commit
    return f"wandb-run:{run.path if isinstance(run.path, str) else run.id}"


def _comet(module, commit: str):
    experiment = module.get_global_experiment()
    if experiment is None:
        return None
    experiment.log_other(KEY, commit)
    return f"comet-run:{experiment.get_key()}"


def _clearml(module, commit: str):
    task = module.Task.current_task()
    if task is None:
        return None
    task.set_user_properties(**{KEY: commit})
    return f"clearml-run:{task.id}"


_TRACKERS = (("mlflow", _mlflow), ("wandb", _wandb), ("comet_ml", _comet), ("clearml", _clearml))


def link_run(commit: str | None = None, repo: str | None = None) -> list[str]:
    """Writes `commit` (the repository's HEAD when not given) into every tracker run that is active in this process.
    Only trackers your code has already imported are looked at."""
    require_main("link_run")
    if commit is None:
        from av_sdk import storage

        commit = storage.open_repository(resolve_repo_root(Path(repo or "."))).resolve("HEAD").commit
    found = []
    for name, link in _TRACKERS:
        module = sys.modules.get(name)
        if module is not None and (tag := link(module, commit)):
            found.append(tag)
    return found
