"""LightGBM: save and commit a booster, or let training do it.

    from av_plugins.lightgbm import aether_vault_callback
    lightgbm.train(params, data, callbacks=[aether_vault_callback("models/booster.txt", every=50)])
"""
from pathlib import Path

from ._shared import commit_outputs, commit_scoped, missing, numbers, push_pending, require_main, resolve_repo_root


def _lightgbm():
    try:
        import lightgbm
    except ImportError as exc:
        raise missing("AetherVaultCallback", "LightGBM", "lightgbm") from exc
    return lightgbm


def save_model(model, path: str, scores: dict | None = None, message: str | None = None, tag: str | None = None) -> str | None:
    """The booster in LightGBM's text format (never a pickle) and one commit."""
    require_main("save_model")
    target = Path(path).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    getattr(model, "booster_", model).save_model(str(target))
    return commit_outputs(target, message or f"booster {target.name}", tags=(tag,) if tag else (), metrics=numbers(scores))


def aether_vault_callback(path: str, every: int = 50, tag: str | None = None):
    """A training callback committing the booster every `every` rounds and after the last one."""
    require_main("aether_vault_callback")
    _lightgbm()
    if every < 1:
        raise ValueError("every must be at least 1")
    target = Path(path).resolve()
    root = resolve_repo_root(target.parent)

    def callback(env) -> None:
        done = env.iteration + 1
        last = done >= env.end_iteration
        if done % every and not last:
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        env.model.save_model(str(target))
        metrics = numbers({f"{entry[0]}-{entry[1]}": entry[2] for entry in env.evaluation_result_list or ()})
        commit_scoped(root, [str(target)], f"round={done}", tags=(tag,) if tag else (), metrics=metrics)
        if last:
            push_pending(root)

    callback.order = 100  # after evaluation has been recorded
    return callback
