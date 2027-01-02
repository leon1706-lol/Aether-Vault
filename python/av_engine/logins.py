"""Sign-ins other tools already keep on this PC. Only where they are is recorded (`login:TOOL[:DETAIL]`); the secret is
read when it is used and goes to that tool's own address, nowhere else."""
from __future__ import annotations

import base64
import configparser
import json
import netrc
import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path


class LoginError(Exception):
    pass


@dataclass(frozen=True)
class Login:
    """One sign-in that was found. `reference` is empty when the tool reads it itself (an AWS profile)."""

    name: str
    kind: str
    title: str
    reference: str = ""
    url: str = ""
    options: dict[str, str] = field(default_factory=dict)


#: tool -> the hosts its secret may be sent to; "." in front means any host below it
HOSTS = {"huggingface": ("huggingface.co",), "wandb": ("api.wandb.ai",), "kaggle": ("www.kaggle.com",),
         "github": ("api.github.com", "github.com"), "gcloud": (".googleapis.com",),
         "azure": ("management.azure.com", ".azureml.ms"), "gitlab": (), "docker": (), "dvc": ()}
_DOCKER_HUB = "https://index.docker.io/v1/"


def _home() -> Path:
    return Path.home()


def _config(*unix: str, windows: str = "") -> Path:
    if os.name == "nt" and windows:
        variable, _, rest = windows.partition("/")
        return Path(os.environ.get(variable, _home())) / rest
    return _home().joinpath(*unix)


def _run(*argv: str) -> str:
    program = shutil.which(argv[0])
    if not program:
        raise LoginError(f"{argv[0]} is not installed")
    try:
        done = subprocess.run([program, *argv[1:]], capture_output=True, text=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise LoginError(f"{argv[0]} did not run ({type(exc).__name__})") from exc
    if done.returncode or not done.stdout.strip():
        raise LoginError(f"{argv[0]} has no sign-in (status {done.returncode})")
    return done.stdout.strip()


def _text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return ""


def _hf_token() -> str:
    home = Path(os.environ.get("HF_HOME") or _home() / ".cache" / "huggingface")
    return os.environ.get("HF_TOKEN") or _text(home / "token")


def _wandb_key() -> str:
    if os.environ.get("WANDB_API_KEY"):
        return os.environ["WANDB_API_KEY"]
    for name in (".netrc", "_netrc"):
        try:
            entry = netrc.netrc(str(_home() / name)).authenticators("api.wandb.ai")
        except (OSError, netrc.NetrcParseError):
            continue
        if entry:
            return entry[2] or ""
    return ""


def _kaggle_key() -> str:
    try:
        saved = json.loads(_text(Path(os.environ.get("KAGGLE_CONFIG_DIR") or _home() / ".kaggle") / "kaggle.json"))
        return f"{saved['username']}:{saved['key']}"
    except (ValueError, KeyError, TypeError):
        return ""


def _docker_config() -> dict:
    try:
        folder = Path(os.environ.get("DOCKER_CONFIG") or _home() / ".docker")
        found = json.loads(_text(folder / "config.json"))
        return found if isinstance(found, dict) else {}
    except ValueError:
        return {}


def _docker_host(key: str) -> str:
    if key == _DOCKER_HUB:
        return "registry-1.docker.io"
    return key.split("://")[-1].split("/")[0]


def _docker_secret(host: str) -> str:
    config = _docker_config()
    for key, entry in (config.get("auths") or {}).items():
        if _docker_host(key) != host:
            continue
        if entry.get("auth"):
            return base64.b64decode(entry["auth"]).decode()
        helper = (config.get("credHelpers") or {}).get(key) or config.get("credsStore")
        if helper:
            program = shutil.which(f"docker-credential-{helper}")
            if not program:
                raise LoginError(f"docker-credential-{helper} is not installed")
            done = subprocess.run([program, "get"], input=key, capture_output=True, text=True, timeout=60, check=False)
            if done.returncode == 0:
                saved = json.loads(done.stdout)
                return f"{saved['Username']}:{saved['Secret']}"
    raise LoginError(f"docker has no sign-in for {host}")


def _dvc_remotes(path: Path) -> dict[str, dict[str, str]]:
    parser = configparser.ConfigParser()
    try:
        parser.read_string(_text(path))
    except configparser.Error:
        return {}
    return {section.split('"')[1]: dict(parser[section]) for section in parser.sections() if section.count('"') >= 2}


def find(project: Path | None = None) -> list[Login]:
    """What is there, without reading any secret out of another program."""
    found = []
    if _hf_token():
        found.append(Login("huggingface", "huggingface", "Hugging Face", "login:huggingface", "https://huggingface.co"))
    if _wandb_key():
        found.append(Login("wandb", "wandb", "Weights & Biases", "login:wandb", "https://api.wandb.ai"))
    if _kaggle_key():
        found.append(Login("kaggle", "kaggle", "Kaggle", "login:kaggle", "https://www.kaggle.com/api/v1"))
    if shutil.which("gh") and _config(".config", "gh", "hosts.yml", windows="APPDATA/GitHub CLI/hosts.yml").is_file():
        found.append(Login("github", "github", "GitHub command line", "login:github", "https://api.github.com"))
    if shutil.which("glab") and _config(".config", "glab-cli", "config.yml",
                                        windows="LOCALAPPDATA/glab-cli/config.yml").is_file():
        host = os.environ.get("GITLAB_HOST", "gitlab.com").split("://")[-1].rstrip("/")
        found.append(Login("gitlab", "gitlab", f"GitLab command line ({host})", f"login:gitlab:{host}", f"https://{host}"))
    if shutil.which("gcloud") and _config(".config", "gcloud", windows="APPDATA/gcloud").is_dir():
        found.append(Login("google", "vertex", "Google Cloud command line", "login:gcloud"))
    if shutil.which("az") and (_home() / ".azure" / "azureProfile.json").is_file():
        found.append(Login("azure", "azureml", "Azure command line", "login:azure"))
    profiles = configparser.ConfigParser()
    try:
        profiles.read_string(_text(Path(os.environ.get("AWS_SHARED_CREDENTIALS_FILE") or _home() / ".aws" / "credentials")))
    except configparser.Error:
        pass
    for profile in profiles.sections():
        found.append(Login(f"aws-{profile}", "s3", f"AWS profile {profile}", options={"AWS_PROFILE": profile}))
    for key in _docker_config().get("auths") or {}:
        host = _docker_host(key)
        found.append(Login(f"docker-{host.replace(':', '-')}", "oci", f"Docker sign-in for {host}",
                           f"login:docker:{host}", f"https://{host}"))
    if project:
        path = project / ".dvc" / "config.local"
        for remote, values in _dvc_remotes(path).items():
            if values.get("access_key_id") and values.get("secret_access_key"):
                found.append(Login(f"dvc-{remote}", "s3", f"DVC remote {remote} of this project",
                                   f"login:dvc:{remote}:{path.resolve()}",
                                   options={"AWS_ACCESS_KEY_ID": values["access_key_id"]}))
    return found


def check_reference(reference: str) -> tuple[str, str]:
    """(tool, detail) of a `login:` reference."""
    tool, _, detail = reference.partition(":")[2].partition(":")
    if tool not in HOSTS or (tool in ("gitlab", "docker", "dvc") and not detail):
        raise LoginError(f"'{reference}' names no sign-in av can read")
    return tool, detail


def allowed(reference: str, host: str) -> bool:
    """May this sign-in be sent to `host`? "" is the adapter's own default address, or a bucket's for DVC."""
    tool, detail = check_reference(reference)
    if not host:
        return tool != "gitlab" or detail == "gitlab.com"
    if tool == "dvc":
        return False
    host = host.lower()
    hosts = (detail.split(":")[0],) if tool in ("gitlab", "docker") else HOSTS[tool]
    if tool == "docker" and hosts == ("index.docker.io",):
        hosts += ("docker.io", "registry-1.docker.io")  # Docker Hub answers to all three
    return any(host.endswith(h) if h.startswith(".") else host == h for h in hosts)


def read(reference: str) -> str:
    """The secret, now. Never log what this returns."""
    tool, detail = check_reference(reference)
    if tool == "github":
        return _run("gh", "auth", "token")
    if tool == "gitlab":
        return _run("glab", "config", "get", "token", "--host", detail)
    if tool == "gcloud":
        return _run("gcloud", "auth", "print-access-token")
    if tool == "azure":
        return _run("az", "account", "get-access-token", "--query", "accessToken", "-o", "tsv")
    if tool == "docker":
        return _docker_secret(detail)
    if tool == "dvc":
        remote, _, path = detail.partition(":")
        value = _dvc_remotes(Path(path)).get(remote, {}).get("secret_access_key", "")
    else:
        value = {"huggingface": _hf_token, "wandb": _wandb_key, "kaggle": _kaggle_key}[tool]()
    if not value:
        raise LoginError(f"the {tool} sign-in is gone; sign in with that tool again, or remove the connection")
    return value
