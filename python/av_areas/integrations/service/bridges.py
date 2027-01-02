"""Git LFS, DVC and MLflow keep their commands while their files are stored in AV. Only that tool's local settings are
changed, after `context.extra["confirm"](heading, changes)`, and removing puts them back."""
from __future__ import annotations

import json
import secrets
import shutil
import socket
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

from av_core.errors import AVError
from av_engine import repo as engine_repo
from av_engine.fsutil import module_command

from .. import contracts

_AGENT = "lfs.customtransfer.aether-vault"
_PREVIOUS = "av.bridge.previousagent"


def _git(folder: Path, *args: str, check: bool = True) -> str:
    done = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, check=False)
    if check and done.returncode != 0:
        raise AVError("validation", f"git {' '.join(args[:2])} failed: {done.stderr.strip()}")
    return done.stdout.strip()


def _git_root(here: Path) -> Path:
    if not shutil.which("git"):
        raise AVError("validation", "git is not installed")
    found = _git(here, "rev-parse", "--show-toplevel", check=False)
    if not found:
        raise AVError("validation", "run this inside the Git project")
    return Path(found)


def _settings(repo: Path) -> dict[str, str]:
    run = '"{}" {} bridge lfs-agent'.format(*(Path(p).as_posix() for p in module_command("av_cli.main")[1:]))
    return {f"{_AGENT}.path": sys.executable, f"{_AGENT}.args": run,
            f"{_AGENT}.concurrent": "false", "lfs.standalonetransferagent": "aether-vault", "av.bridge.repo": str(repo)}


def _vault(repo: str | None, default: Path) -> Path:
    target = Path(repo).resolve() if repo else default
    if not (target / ".av").is_dir():
        target.mkdir(parents=True, exist_ok=True)
        engine_repo._init_repo_structure(target)
    return target


def _confirm(context, heading: str, changes: dict[str, str]) -> None:
    confirm = context.extra.get("confirm")
    if confirm:
        confirm(heading, changes)


def _project(here: Path, command: str, *names: str) -> Path:
    """The top folder of the project `here` is in, recognised by one of `names`."""
    for folder in (here, *here.parents):
        if any((folder / name).exists() for name in names):
            return folder
    raise AVError("validation", f"run this inside a {command} project")


def _dvc(project: Path, *args: str, check: bool = True) -> str:
    program = shutil.which("dvc")
    if not program:
        raise AVError("validation", "dvc is not installed")
    done = subprocess.run([program, *args], cwd=project, capture_output=True, text=True, check=False)
    if check and done.returncode != 0:
        raise AVError("validation", f"dvc {' '.join(args[:2])} failed: {done.stderr.strip()}")
    return done.stdout.strip()


def _dvc_state(project: Path) -> Path:
    return project / ".dvc" / "tmp" / "av-bridge.json"


def _setup_git_lfs(request: contracts.BridgeTool, context) -> tuple[Path, dict[str, str], str]:
    root = _git_root(Path(request.folder))
    target = Path(request.repo).resolve() if request.repo else root
    if not shutil.which("git-lfs"):
        raise AVError("validation", "git-lfs is not installed")
    changes = _settings(target)
    _confirm(context, f"In {root}, `git lfs install --local` is run and these local settings are set:", changes)
    _vault(str(target), root)
    before = _git(root, "config", "--local", "--get", "lfs.standalonetransferagent", check=False)
    if before and before != "aether-vault":
        _git(root, "config", "--local", _PREVIOUS, before)
    _git(root, "lfs", "install", "--local")
    for key, value in changes.items():
        _git(root, "config", "--local", key, value)
    return target, changes, f"Git LFS now stores in {target}. `git push` and `git lfs pull` work as before."


def _setup_dvc(request: contracts.BridgeTool, context) -> tuple[Path, dict[str, str], str]:
    project = _project(Path(request.folder), "DVC", ".dvc")
    target = Path(request.repo).resolve() if request.repo else project
    state = _dvc_state(project)
    if state.is_file():
        saved = json.loads(state.read_text(encoding="utf-8"))
    else:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            saved = {"port": probe.getsockname()[1], "token": secrets.token_hex(32),  # never starts with "-", which dvc would read as an option
                     "previous": _dvc(project, "config", "--local", "core.remote", check=False)}
    changes = {"remote av": f"http://127.0.0.1:{saved['port']}", "default remote": "av"}
    _confirm(context, f"In {project}, .dvc/config.local is changed:", changes)
    saved["repo"] = str(_vault(str(target), project))
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text(json.dumps(saved), encoding="utf-8")
    _dvc(project, "remote", "add", "--local", "--force", "av", f"http://127.0.0.1:{saved['port']}")
    for key, value in (("auth", "custom"), ("custom_auth_header", "X-AV-Token"), ("password", saved["token"]), ("method", "PUT")):
        _dvc(project, "remote", "modify", "--local", "av", key, value)
    _dvc(project, "config", "--local", "core.remote", "av")
    return target, changes, "Run `av bridge serve` in this project, then `dvc push` and `dvc pull` as before."


def _setup_mlflow(request: contracts.BridgeTool, context) -> tuple[Path, dict[str, str], str]:
    target = Path(request.repo).resolve() if request.repo else Path(request.folder).resolve()
    _vault(str(target), target)
    address = "avmlflow://" + ("" if target.as_posix().startswith("/") else "/") + quote(target.as_posix(), safe="/:")
    return target, {"artifact location": address}, (
        "Nothing of MLflow was changed. Use this address for new experiments:\n"
        f"  mlflow.create_experiment(NAME, artifact_location=\"{address}\")\n"
        f"or start the server with `--default-artifact-root {address}`.")


SETUP = {"git-lfs": _setup_git_lfs, "dvc": _setup_dvc, "mlflow": _setup_mlflow}


def setup(request: contracts.BridgeTool, context) -> dict:
    """`told` is what to say to a person; it is not part of the JSON answer."""
    target, changes, told = SETUP[request.tool](request, context)
    return {"answer": {"tool": request.tool, "repo": str(target), "changes": changes}, "told": told}


def serve(request: contracts.Folder, context) -> dict:
    """Serves until interrupted. `context.extra["serving"](answer)` is called once it listens."""
    from av_integrations.bridges.dvc_server import DvcServer

    project = _project(Path(request.folder), "DVC", ".dvc")
    state = _dvc_state(project)
    if not state.is_file():
        raise AVError("validation", "run `av bridge setup dvc` first")
    saved = json.loads(state.read_text(encoding="utf-8"))
    try:
        server = DvcServer(Path(saved["repo"]), saved["port"], saved["token"])
    except OSError as error:
        raise AVError("validation",
                      f"port {saved['port']} cannot be used ({error}); is `av bridge serve` already running?") from error
    answer = {"serving": f"http://127.0.0.1:{saved['port']}", "repo": saved["repo"]}
    told = context.extra.get("serving")
    if told:
        told(answer)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.close_session()
        server.server_close()
    return answer


def status(request: contracts.Folder, context) -> dict:
    here = Path(request.folder)
    lfs = {"active": False, "repo": ""}
    dvc = {"active": False, "repo": ""}
    if shutil.which("git") and _git(here, "rev-parse", "--show-toplevel", check=False):
        if _git(here, "config", "--local", "--get", "lfs.standalonetransferagent", check=False) == "aether-vault":
            lfs = {"active": True, "repo": _git(here, "config", "--local", "--get", "av.bridge.repo", check=False)}
    for folder in (here, *here.parents):
        if _dvc_state(folder).is_file():
            dvc = {"active": True, "repo": json.loads(_dvc_state(folder).read_text(encoding="utf-8"))["repo"]}
            break
    return {"git-lfs": lfs, "dvc": dvc}


def remove(request: contracts.BridgeTool, context) -> dict:
    here = Path(request.folder)
    if request.tool == "git-lfs":
        root = _git_root(here)
        previous = _git(root, "config", "--local", "--get", _PREVIOUS, check=False)
        for key in [*_settings(root), _PREVIOUS]:
            _git(root, "config", "--local", "--unset", key, check=False)
        if previous:
            _git(root, "config", "--local", "lfs.standalonetransferagent", previous)
    elif request.tool == "dvc":
        project = _project(here, "DVC", ".dvc")
        state = _dvc_state(project)
        if state.is_file():
            previous = json.loads(state.read_text(encoding="utf-8")).get("previous", "")
            _dvc(project, "remote", "remove", "--local", "av", check=False)
            _dvc(project, "config", "--local", *(["core.remote", previous] if previous else ["--unset", "core.remote"]),
                 check=False)
            state.unlink()
    return {"removed": request.tool}


def lfs_agent(request: contracts.Folder, context) -> dict:
    """Run by git-lfs: speaks its transfer protocol on `context.extra["input"]` and `["output"]`."""
    from av_integrations.bridges import lfs

    root = _git_root(Path(request.folder))
    repo = _git(root, "config", "--get", "av.bridge.repo", check=False) or str(root)
    lfs.serve(Path(repo), context.extra["input"], context.extra["output"],
              Path(_git(root, "rev-parse", "--absolute-git-dir")) / "lfs" / "tmp")
    return {}
