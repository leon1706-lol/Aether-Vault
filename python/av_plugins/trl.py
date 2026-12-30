"""TRL trainers: the Transformers callback, with the reward and preference numbers TRL logs kept as metrics.

    from av_plugins.trl import AetherVaultTrlCallback
    SFTTrainer(..., callbacks=[AetherVaultTrlCallback(tag="dpo-1")])
"""
from ._shared import missing, numbers, require_main

try:
    from .transformers import AetherVaultTrainerCallback
except ImportError as exc:
    raise missing("AetherVaultTrlCallback", "TRL and Transformers", "trl") from exc

_REWARD = ("reward", "margin", "accuracy", "kl")


class AetherVaultTrlCallback(AetherVaultTrainerCallback):
    """Commits the Trainer's checkpoints. Reward, margin, accuracy and KL numbers are often logged at other steps than the
    loss, so the last value of each is kept."""

    def __init__(self, dataset_paths: str | list[str] | None = None, tag: str | None = None):
        require_main("AetherVaultTrlCallback")
        super().__init__(dataset_paths=dataset_paths, tag=tag)

    @staticmethod
    def _latest_numeric_metrics(state) -> dict:
        kept = AetherVaultTrainerCallback._latest_numeric_metrics(state)
        for entry in state.log_history:
            kept.update({k: v for k, v in numbers(entry).items() if any(word in k.lower() for word in _REWARD)})
        return kept
