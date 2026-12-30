"""PEFT: an adapter is committed together with a note of the base model it belongs to.

    from av_plugins.peft import save_adapter
    save_adapter(model, "adapters/lora-1", metrics={"loss": 0.2})
"""
import json
from pathlib import Path

from ._shared import commit_scoped, numbers, push_pending, require_main, resolve_repo_root

NOTE = "av_base.json"


def _base_of(model) -> str:
    for config in (getattr(model, "peft_config", None) or {}).values():
        name = getattr(config, "base_model_name_or_path", None)
        if name:
            return str(name)
    return ""


def save_adapter(model, path: str, base: str | None = None, message: str | None = None, metrics: dict | None = None,
                 tag: str | None = None) -> str | None:
    """`model.save_pretrained(path)` and one commit. `base` names the base model: a name, or a folder or file of this
    repository, whose current commit is then recorded in `av_base.json`."""
    require_main("save_adapter")
    folder = Path(path).resolve()
    model.save_pretrained(str(folder))
    root = resolve_repo_root(folder)
    named = base or _base_of(model)
    note = {"base_model": named}
    if named and (Path(named).resolve().exists()) and Path(named).resolve().is_relative_to(root):
        from av_sdk import storage

        note = {"base_model": Path(named).resolve().relative_to(root).as_posix(),
                "base_commit": storage.open_repository(root).resolve("HEAD").commit}
    (folder / NOTE).write_bytes((json.dumps(note, indent=2) + "\n").encode("utf-8"))
    tags = ("adapter",) + ((tag,) if tag else ())
    return commit_scoped(root, [str(folder)], message or f"adapter {folder.name} for {note['base_model'] or 'a base model'}",
                         tags=tags, metrics=numbers(metrics))


def finish(path: str) -> None:
    push_pending(resolve_repo_root(Path(path).resolve().parent))
