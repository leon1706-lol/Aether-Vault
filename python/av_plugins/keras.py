"""Keras 3 and `tf.keras`: the model is saved and committed at the end of an epoch.

    from av_plugins.keras import AetherVaultCallback
    model.fit(x, y, callbacks=[AetherVaultCallback("checkpoints/model.keras", tag="experiment-1")])
"""
from pathlib import Path

from ._shared import commit_scoped, missing, numbers, push_pending, require_main, resolve_repo_root

try:
    from keras.callbacks import Callback
except ImportError:
    try:
        from tensorflow.keras.callbacks import Callback
    except ImportError as exc:
        raise missing("AetherVaultCallback", "Keras", "keras") from exc


class AetherVaultCallback(Callback):
    """Saves the model to `path` every `every` epochs and commits it with the epoch's metrics. A path ending in
    `.weights.h5` saves only the weights."""

    def __init__(self, path: str, every: int = 1, tag: str | None = None, dataset_paths: str | list[str] | None = None):
        super().__init__()
        require_main("AetherVaultCallback")
        if every < 1:
            raise ValueError("every must be at least 1")
        self.path, self.every, self.tag = Path(path).resolve(), every, tag
        self.dataset_paths = [dataset_paths] if isinstance(dataset_paths, str) else dataset_paths
        self.root = resolve_repo_root(self.path.parent)

    def on_train_begin(self, logs=None) -> None:
        if self.dataset_paths:
            commit_scoped(self.root, list(self.dataset_paths), f"datasets for {self.tag or 'run'}", tags=("dataset",))

    def on_epoch_end(self, epoch, logs=None) -> None:
        if (epoch + 1) % self.every:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.name.endswith(".weights.h5"):
            self.model.save_weights(self.path)
        else:
            self.model.save(self.path)
        commit_scoped(self.root, [str(self.path)], f"epoch={epoch}", tags=(self.tag,) if self.tag else (),
                      metrics=numbers(logs))

    def on_train_end(self, logs=None) -> None:
        push_pending(self.root)


def commit_checkpoint(folder: str, message: str, metrics: dict | None = None, tag: str | None = None) -> str | None:
    """Commits a TensorFlow checkpoint or SavedModel folder that was just written."""
    require_main("commit_checkpoint")
    where = Path(folder).resolve()
    return commit_scoped(resolve_repo_root(where), [str(where)], message, tags=(tag,) if tag else (),
                         metrics=numbers(metrics))
