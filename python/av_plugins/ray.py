"""Ray Train: every reported checkpoint is copied into the repository and committed by the driver.

    from av_plugins.ray import AetherVaultCallback
    TorchTrainer(..., run_config=RunConfig(callbacks=[AetherVaultCallback("/work/project/checkpoints")]))
"""
import shutil
from pathlib import Path

from ._shared import TrainingPlugin, missing, numbers, push_pending, resolve_repo_root

try:
    from ray.train import UserCallback
except ImportError as exc:
    raise missing("AetherVaultCallback", "Ray Train V2 (the default; do not set RAY_TRAIN_V2_ENABLED=0)", "ray") from exc


class AetherVaultCallback(UserCallback, TrainingPlugin):
    def __init__(self, directory: str, tag: str | None = None):
        self._setup("AetherVaultCallback", tag)
        self.directory = Path(directory).resolve()
        self._reports = 0

    def after_report(self, run_context, metrics, checkpoint=None, **kwargs) -> None:
        if checkpoint is None:
            return
        self._reports += 1
        self.directory.mkdir(parents=True, exist_ok=True)
        target = self.directory / "latest"
        shutil.rmtree(target, ignore_errors=True)
        checkpoint.to_directory(str(target))
        root = resolve_repo_root(self.directory)
        first = metrics[0] if isinstance(metrics, list) else metrics
        self._commit_checkpoint(root, [target], f"report={self._reports}", numbers(first))

    def after_run_end(self, *args, **kwargs) -> None:  # pragma: no cover - not called by every Ray version
        push_pending(resolve_repo_root(self.directory.parent))
