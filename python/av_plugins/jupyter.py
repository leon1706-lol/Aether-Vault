"""Notebooks: `%load_ext av_plugins.jupyter`, then

    %av status
    %%av_commit "trained the baseline" models/model.pt
    train()

and, to commit every time a notebook is saved, in `jupyter_server_config.py`:

    from av_plugins.jupyter import post_save_hook
    c.FileContentsManager.post_save_hook = post_save_hook
"""
import shlex
from pathlib import Path

from ._shared import commit_outputs, require_main, resolve_repo_root


def _status(root: Path) -> str:
    from av_sdk import Repo

    state = Repo(root).status()
    staged = state.get("staged") or []
    return f"branch {state.get('branch', '?')}: {len(staged)} staged"


def _log(root: Path, limit: int = 5) -> str:
    from av_sdk import Repo

    return "\n".join(f"{c.get('hash', '')[:12]} {c.get('message', '')}" for c in Repo(root).log(limit=limit))


def line_magic(line: str) -> None:
    words = line.split()
    command = words[0] if words else "status"
    if command not in ("status", "log"):
        raise ValueError("use `%av status` or `%av log`; commit with `%%av_commit`")
    root = resolve_repo_root(Path.cwd())
    print(_status(root) if command == "status" else _log(root))


def cell_magic(shell, line: str, cell: str) -> None:
    """Runs the cell, and commits the named paths only when it ran without an error."""
    words = shlex.split(line)
    if len(words) < 2:
        raise ValueError('usage: %%av_commit "message" PATH [PATH ...]')
    require_main("%%av_commit")
    result = shell.run_cell(cell)
    if not result.success:
        print("The cell failed, so nothing was committed.")
        return
    done = commit_outputs(words[1:], words[0])
    print(f"committed {done[:12]}" if done else "nothing to commit")


def load_ipython_extension(shell) -> None:
    shell.register_magic_function(line_magic, "line", "av")
    shell.register_magic_function(lambda line, cell: cell_magic(shell, line, cell), "cell", "av_commit")


def post_save_hook(model, os_path, contents_manager=None, **kwargs) -> None:
    """A Jupyter server hook: a saved notebook inside a repository is committed. A save never fails because of it."""
    if model.get("type") != "notebook":
        return
    try:
        require_main("post_save_hook")
        commit_outputs(os_path, f"notebook {Path(os_path).name} saved", tags=("notebook",))
    except Exception as exc:  # noqa: BLE001 - saving the notebook matters more than committing it
        if contents_manager is not None:
            contents_manager.log.warning("Aether-Vault did not commit %s: %s", os_path, exc)
