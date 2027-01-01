"""`av bridge`: keep using another tool's commands while its files are stored in AV. Only that tool's local settings are
changed, after they are shown, and `remove` puts them back."""
from __future__ import annotations

import json
import secrets
import shutil
import socket
import subprocess
import sys
from urllib.parse import quote

from .core import *  # noqa: F401,F403 -- shared prelude (stdlib + helpers)
from .core import _init_repo_structure, current_output_mode, emit_json, fail
from av_engine.fsutil import module_command

_AGENT = "lfs.customtransfer.aether-vault"
_PREVIOUS = "av.bridge.previousagent"


def _git(folder: Path, *args: str, check: bool = True) -> str:
    done = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, check=False)
    if check and done.returncode != 0:
        fail(None, "validation", f"git {' '.join(args[:2])} failed: {done.stderr.strip()}", command="bridge")
    return done.stdout.strip()


def _git_root() -> Path:
    if not shutil.which("git"):
        fail(None, "validation", "git is not installed", command="bridge")
    found = _git(Path.cwd(), "rev-parse", "--show-toplevel", check=False)
    if not found:
        fail(None, "validation", "run this inside the Git project", command="bridge")
    return Path(found)


def _settings(repo: Path) -> dict[str, str]:
    return {f"{_AGENT}.path": sys.executable, f"{_AGENT}.args": '"{}" {} bridge lfs-agent'.format(*(Path(p).as_posix() for p in module_command("av_cli.main")[1:])),
            f"{_AGENT}.concurrent": "false", "lfs.standalonetransferagent": "aether-vault", "av.bridge.repo": str(repo)}


@click.group()
def bridge() -> None:
    """Git LFS, DVC and MLflow storing in AV: setup, serve, status, remove."""


def _vault(repo: str | None, default: Path) -> Path:
    target = Path(repo).resolve() if repo else default
    if not (target / ".av").is_dir():
        target.mkdir(parents=True, exist_ok=True)
        _init_repo_structure(target)
    return target


def _confirm(yes: bool, heading: str, changes: dict[str, str]) -> None:
    if yes:
        return
    if current_output_mode() == "json" or not _at_terminal():
        fail(None, "validation", "add --yes to confirm the changes", command="bridge", data={"changes": changes})
    click.echo(heading)
    for key, value in changes.items():
        click.echo(f"  {key} = {value}")
    click.confirm("Continue?", abort=True)


def _project(command: str, *names: str) -> Path:
    """The top folder of the project this is run in, recognised by one of `names`."""
    here = Path.cwd().resolve()
    for folder in (here, *here.parents):
        if any((folder / name).exists() for name in names):
            return folder
    fail(None, "validation", f"run this inside a {command} project", command="bridge")


def _dvc(project: Path, *args: str, check: bool = True) -> str:
    program = shutil.which("dvc")
    if not program:
        fail(None, "validation", "dvc is not installed", command="bridge")
    done = subprocess.run([program, *args], cwd=project, capture_output=True, text=True, check=False)
    if check and done.returncode != 0:
        fail(None, "validation", f"dvc {' '.join(args[:2])} failed: {done.stderr.strip()}", command="bridge")
    return done.stdout.strip()


def _dvc_state(project: Path) -> Path:
    return project / ".dvc" / "tmp" / "av-bridge.json"


def _setup_git_lfs(repo: str | None, yes: bool) -> tuple[Path, dict[str, str], str]:
    root = _git_root()
    target = Path(repo).resolve() if repo else root
    if not shutil.which("git-lfs"):
        fail(None, "validation", "git-lfs is not installed", command="bridge")
    changes = _settings(target)
    _confirm(yes, f"In {root}, `git lfs install --local` is run and these local settings are set:", changes)
    _vault(str(target), root)
    before = _git(root, "config", "--local", "--get", "lfs.standalonetransferagent", check=False)
    if before and before != "aether-vault":
        _git(root, "config", "--local", _PREVIOUS, before)
    _git(root, "lfs", "install", "--local")
    for key, value in changes.items():
        _git(root, "config", "--local", key, value)
    return target, changes, f"Git LFS now stores in {target}. `git push` and `git lfs pull` work as before."


def _setup_dvc(repo: str | None, yes: bool) -> tuple[Path, dict[str, str], str]:
    project = _project("DVC", ".dvc")
    target = Path(repo).resolve() if repo else project
    state = _dvc_state(project)
    if state.is_file():
        saved = json.loads(state.read_text(encoding="utf-8"))
    else:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            saved = {"port": probe.getsockname()[1], "token": secrets.token_hex(32),  # never starts with "-", which dvc would read as an option
                     "previous": _dvc(project, "config", "--local", "core.remote", check=False)}
    changes = {"remote av": f"http://127.0.0.1:{saved['port']}", "default remote": "av"}
    _confirm(yes, f"In {project}, .dvc/config.local is changed:", changes)
    saved["repo"] = str(_vault(str(target), project))
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text(json.dumps(saved), encoding="utf-8")
    _dvc(project, "remote", "add", "--local", "--force", "av", f"http://127.0.0.1:{saved['port']}")
    for key, value in (("auth", "custom"), ("custom_auth_header", "X-AV-Token"), ("password", saved["token"]), ("method", "PUT")):
        _dvc(project, "remote", "modify", "--local", "av", key, value)
    _dvc(project, "config", "--local", "core.remote", "av")
    return target, changes, "Run `av bridge serve` in this project, then `dvc push` and `dvc pull` as before."


def _setup_mlflow(repo: str | None, yes: bool) -> tuple[Path, dict[str, str], str]:
    target = Path(repo).resolve() if repo else Path.cwd().resolve()
    _vault(str(target), target)
    address = "avmlflow://" + ("" if target.as_posix().startswith("/") else "/") + quote(target.as_posix(), safe="/:")
    return target, {"artifact location": address}, (
        "Nothing of MLflow was changed. Use this address for new experiments:\n"
        f"  mlflow.create_experiment(NAME, artifact_location=\"{address}\")\n"
        f"or start the server with `--default-artifact-root {address}`.")


_SETUP = {"git-lfs": _setup_git_lfs, "dvc": _setup_dvc, "mlflow": _setup_mlflow}


@bridge.command("setup")
@click.argument("tool", type=click.Choice(sorted(_SETUP)))
@click.option("--repo", type=click.Path(file_okay=False), help="AV repository that keeps the files (default: this project).")
@click.option("--yes", is_flag=True, help="Do not ask.")
def bridge_setup(tool: str, repo: str | None, yes: bool) -> None:
    """Store the files of TOOL in AV."""
    target, changes, told = _SETUP[tool](repo, yes)
    if current_output_mode() == "json":
        emit_json(None, "bridge", {"tool": tool, "repo": str(target), "changes": changes})
    else:
        click.echo(told)


@bridge.command("serve")
def bridge_serve() -> None:
    """The local server DVC pushes to and pulls from. Stop it with Ctrl+C."""
    from av_integrations.bridges.dvc_server import DvcServer

    project = _project("DVC", ".dvc")
    state = _dvc_state(project)
    if not state.is_file():
        fail(None, "validation", "run `av bridge setup dvc` first", command="bridge")
    saved = json.loads(state.read_text(encoding="utf-8"))
    try:
        server = DvcServer(Path(saved["repo"]), saved["port"], saved["token"])
    except OSError as error:
        fail(None, "validation", f"port {saved['port']} cannot be used ({error}); is `av bridge serve` already running?",
             command="bridge")
    if current_output_mode() == "json":
        emit_json(None, "bridge", {"serving": f"http://127.0.0.1:{saved['port']}", "repo": saved["repo"]})
    else:
        click.echo(f"Serving DVC on 127.0.0.1:{saved['port']}, storing in {saved['repo']}. Stop with Ctrl+C.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.close_session()
        server.server_close()


@bridge.command("status")
def bridge_status() -> None:
    """What this project's tools store in AV."""
    here = Path.cwd().resolve()
    lfs = {"active": False, "repo": ""}
    dvc = {"active": False, "repo": ""}
    if shutil.which("git") and _git(here, "rev-parse", "--show-toplevel", check=False):
        if _git(here, "config", "--local", "--get", "lfs.standalonetransferagent", check=False) == "aether-vault":
            lfs = {"active": True, "repo": _git(here, "config", "--local", "--get", "av.bridge.repo", check=False)}
    for folder in (here, *here.parents):
        if _dvc_state(folder).is_file():
            dvc = {"active": True, "repo": json.loads(_dvc_state(folder).read_text(encoding="utf-8"))["repo"]}
            break
    result = {"git-lfs": lfs, "dvc": dvc}
    if current_output_mode() == "json":
        emit_json(None, "bridge", result)
    else:
        for name, found in result.items():
            click.echo(f"{name}: stores in {found['repo']}" if found["active"] else f"{name}: not bridged")


@bridge.command("remove")
@click.argument("tool", type=click.Choice(sorted(_SETUP)))
def bridge_remove(tool: str) -> None:
    """Put the tool's settings back. The stored files stay in AV."""
    if tool == "git-lfs":
        root = _git_root()
        previous = _git(root, "config", "--local", "--get", _PREVIOUS, check=False)
        for key in [*_settings(root), _PREVIOUS]:
            _git(root, "config", "--local", "--unset", key, check=False)
        if previous:
            _git(root, "config", "--local", "lfs.standalonetransferagent", previous)
    elif tool == "dvc":
        project = _project("DVC", ".dvc")
        state = _dvc_state(project)
        if state.is_file():
            previous = json.loads(state.read_text(encoding="utf-8")).get("previous", "")
            _dvc(project, "remote", "remove", "--local", "av", check=False)
            _dvc(project, "config", "--local", *(["core.remote", previous] if previous else ["--unset", "core.remote"]),
                 check=False)
            state.unlink()
    note = "Experiments keep their address; give new ones another." if tool == "mlflow" else ""
    if current_output_mode() == "json":
        emit_json(None, "bridge", {"removed": tool})
    else:
        click.echo(f"Removed the {tool} bridge. Files already stored stay in AV. {note}".strip())


@bridge.command("lfs-agent", hidden=True)
def bridge_lfs_agent() -> None:
    """Run by git-lfs, not by hand."""
    from av_integrations.bridges import lfs

    root = _git_root()
    repo = _git(root, "config", "--get", "av.bridge.repo", check=False) or str(root)
    lfs.serve(Path(repo), sys.stdin, sys.stdout, Path(_git(root, "rev-parse", "--absolute-git-dir")) / "lfs" / "tmp")


def _at_terminal() -> bool:
    from . import ui

    return ui.can_ask()
