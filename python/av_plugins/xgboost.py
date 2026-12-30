"""XGBoost: save and commit a booster, or let training do it.

    from av_plugins.xgboost import AetherVaultCallback
    xgboost.train(params, data, callbacks=[AetherVaultCallback("models/booster.json", every=50)])
"""
from pathlib import Path

from ._shared import commit_outputs, commit_scoped, missing, numbers, push_pending, require_main, resolve_repo_root

try:
    from xgboost.callback import TrainingCallback
except ImportError as exc:
    raise missing("AetherVaultCallback", "XGBoost", "xgboost") from exc


def save_model(model, path: str, scores: dict | None = None, message: str | None = None, tag: str | None = None) -> str | None:
    """`model.save_model(path)` (use `.json` or `.ubj`, not a pickle) and one commit."""
    require_main("save_model")
    target = Path(path).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    model.save_model(str(target))
    return commit_outputs(target, message or f"booster {target.name}", tags=(tag,) if tag else (), metrics=numbers(scores))


class AetherVaultCallback(TrainingCallback):
    """Commits the booster every `every` rounds and at the end."""

    def __init__(self, path: str, every: int = 50, tag: str | None = None):
        super().__init__()
        require_main("AetherVaultCallback")
        if every < 1:
            raise ValueError("every must be at least 1")
        self.path, self.every, self.tag = Path(path).resolve(), every, tag
        self.root = resolve_repo_root(self.path.parent)
        self._metrics: dict = {}

    def _commit(self, model, round_: int) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        model.save_model(str(self.path))
        commit_scoped(self.root, [str(self.path)], f"round={round_}", tags=(self.tag,) if self.tag else (),
                      metrics=self._metrics)

    def after_iteration(self, model, epoch, evals_log) -> bool:
        self._metrics = numbers({f"{data}-{name}": values[-1] for data, scores in evals_log.items()
                                 for name, values in scores.items()})
        if (epoch + 1) % self.every == 0:
            self._commit(model, epoch + 1)
        return False  # never stops the training

    def after_training(self, model):
        self._commit(model, model.num_boosted_rounds())
        push_pending(self.root)
        return model
