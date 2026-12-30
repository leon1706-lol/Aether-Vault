"""Accelerate: `save_state` on every process, the commit on the main one.

    from av_plugins.accelerate import save_state
    save_state(accelerator, "checkpoints/step-100", metrics={"loss": 0.2})
"""
from pathlib import Path

from ._shared import commit_scoped, numbers, push_pending, require_main, resolve_repo_root


def save_state(accelerator, output_dir: str, message: str | None = None, metrics: dict | None = None,
               tag: str | None = None) -> str | None:
    """`accelerator.save_state(output_dir)`, then one commit of that folder. Returns the commit on the main process."""
    require_main("save_state")
    folder = Path(output_dir).resolve()
    accelerator.save_state(str(folder))
    accelerator.wait_for_everyone()
    if not accelerator.is_main_process:
        return None
    return commit_scoped(resolve_repo_root(folder), [str(folder)], message or f"state {folder.name}",
                         tags=(tag,) if tag else (), metrics=numbers(metrics))


def finish(accelerator, output_dir: str) -> None:
    """Sends what is queued, once, at the end of training."""
    if accelerator.is_main_process:
        push_pending(resolve_repo_root(Path(output_dir).resolve().parent))
