"""JAX and Flax: pytrees saved with Orbax and committed.

    from av_plugins.jax import AetherVaultCheckpointer
    saver = AetherVaultCheckpointer("checkpoints")
    saver.save(step, state, metrics={"loss": loss})
"""
from pathlib import Path

from ._shared import TrainingPlugin, missing, numbers, push_pending, resolve_repo_root


def _orbax():
    try:
        import orbax.checkpoint as ocp
    except ImportError as exc:
        raise missing("AetherVaultCheckpointer", "Orbax", "jax") from exc
    return ocp


class AetherVaultCheckpointer(TrainingPlugin):
    """One folder per step under `directory`, each written by Orbax and then committed."""

    def __init__(self, directory: str, tag: str | None = None):
        self._setup("AetherVaultCheckpointer", tag)
        self.directory = Path(directory).resolve()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.root = resolve_repo_root(self.directory)
        self._checkpointer = _orbax().PyTreeCheckpointer()

    def path(self, step: int) -> Path:
        return self.directory / f"step-{step}"

    def save(self, step: int, state, metrics: dict | None = None) -> str | None:
        """Saves `state` (a Flax state or any pytree) and commits it; returns the commit, or None when nothing changed."""
        target = self.path(step)
        self._checkpointer.save(target, state, force=True)
        return self._commit_checkpoint(self.root, [target], f"step={step}", numbers(metrics))

    def restore(self, step: int | None = None, item=None):
        """The pytree of `step`, or of the newest one; `item` gives its structure back."""
        if step is None:
            steps = sorted(int(p.name[5:]) for p in self.directory.glob("step-*") if p.name[5:].isdigit())
            if not steps:
                raise FileNotFoundError(f"no checkpoint in {self.directory}")
            step = steps[-1]
        return self._checkpointer.restore(self.path(step), item=item)

    def finish(self) -> None:
        push_pending(self.root)
