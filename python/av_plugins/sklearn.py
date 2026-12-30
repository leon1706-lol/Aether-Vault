"""scikit-learn: a fitted model with its parameters and scores.

    from av_plugins.sklearn import save_model
    save_model(model, "models/forest.skops", scores={"accuracy": 0.93})
"""
import pickle
from pathlib import Path

from ._shared import commit_outputs, numbers, require_main


def save_model(model, path: str, scores: dict | None = None, message: str | None = None, tag: str | None = None) -> str | None:
    """A `.skops` path is written in the safe skops format. Anything else is a pickle, which AV stores and never loads."""
    require_main("save_model")
    target = Path(path).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.suffix == ".skops":
        try:
            from skops.io import dump
        except ImportError as exc:
            raise ImportError("a .skops file needs skops: pip install aether-vault[sklearn]") from exc
        dump(model, target)
    else:
        target.write_bytes(pickle.dumps(model))
    params = numbers(model.get_params()) if hasattr(model, "get_params") else {}
    return commit_outputs(target, message or f"{type(model).__name__} {target.name}", tags=(tag,) if tag else (),
                          metrics={**{f"param.{k}": v for k, v in params.items()}, **numbers(scores)})
