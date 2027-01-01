"""av capabilities — what is available here: installed software, this repository, its remote, the account."""
from .core import *  # noqa: F401,F403 -- shared prelude (stdlib + helpers)
from .core import configured_remote, current_output_mode, emit_json
from av_engine import repoformat
from av_engine import editions


def driver_status_text() -> str:
    """AV Driver's state for this table. Reads its small state file; never imports or starts the Driver."""
    import importlib.util

    if importlib.util.find_spec("av_driver") is None:
        return 'Not installed (pip install "aether-vault-lite[driver]")'
    import json
    import os
    from pathlib import Path

    home = Path(os.environ["AV_DRIVER_HOME"]) if os.environ.get("AV_DRIVER_HOME") else Path.home() / ".aether-vault" / "driver"
    try:
        state = json.loads((home / "state.json").read_text(encoding="utf-8"))
        phase, off = state.get("phase"), bool(state.get("off"))
    except (OSError, ValueError, AttributeError):
        phase, off = "not_installed", False
    if phase == "active":
        return "Switched off (av driver on)" if off else "Installed, active"
    return "Installed, not enabled (av driver enable)"


def software_layer() -> list[dict]:
    lite, installed = editions.is_lite(), editions.main_installed()
    rows = []
    for name, edition_of in editions.CAPABILITIES.items():
        if edition_of == "lite" or not lite:
            status = "Available"
        else:
            status = "Installed, not active (av edition --set main)" if installed else "Not installed"
        rows.append({"name": name, "edition": edition_of, "status": status})
    rows.append({"name": "AV Driver (optional)", "edition": "lite", "status": driver_status_text()})
    return rows


def repository_layer(repo_root) -> dict | None:
    if repo_root is None:
        return None
    config = load_config(repo_root)
    problem = repoformat.problem(config)
    return {"format": config.get("format", 1), "compatible": problem is None, "problem": problem,
            "features": repoformat.features(repo_root)}


def remote_layer(repo_root) -> dict | None:
    """The configured remote's /api/health; `unknown` when it cannot be reached, never an error."""
    url = configured_remote(load_config(repo_root)) if repo_root is not None else None
    if not url:
        return None
    import requests

    layer = {"url": url, "status": "unknown", "version": None}
    try:
        response = requests.get(f"{url.rstrip('/')}/api/health", timeout=3)
        response.raise_for_status()
        layer.update(status="reachable", version=response.json().get("version"))
    except (requests.RequestException, ValueError, AttributeError):
        pass
    return layer


def account_layer() -> dict:
    from av_engine import accounts_store

    try:
        data = accounts_store.load()
        name, entry = accounts_store.get(data, None)
    except accounts_store.AccountError:
        return {"signed_in": False}
    return {"signed_in": True, "name": name, "kind": entry.get("kind"), "url": entry.get("url")}


@click.command()
def capabilities() -> None:
    """Show what can be used here, in four layers: installed software, repository, remote server and account.
    Installing AV Main does not by itself give an account permission to use every hosted service."""
    repo_root = find_repo_root()
    data = {"edition": editions.current(), "software": software_layer(), "repository": repository_layer(repo_root),
            "remote": remote_layer(repo_root), "account": account_layer()}
    if current_output_mode() == "json":
        emit_json(None, "capabilities", data=data)
        return
    click.echo(f"Aether Vault Edition: {data['edition'].capitalize()}\n")
    for row in data["software"]:
        click.echo(f"{row['name']}: {row['status']}")
    repository = data["repository"]
    if repository is None:
        click.echo("\nRepository: none here")
    else:
        click.echo(f"\nRepository format: {'Compatible' if repository['compatible'] else repository['problem']}")
        for feature in repository["features"]:
            click.echo(f"  {feature['name']} ({feature['where']}, {feature['edition']})")
    remote = data["remote"]
    click.echo(f"\nRemote server: {remote['url']} ({remote['status']})" if remote else "\nRemote server: none configured")
    account = data["account"]
    click.echo(f"Account: {account['name']}" if account["signed_in"] else "Account: not signed in")
