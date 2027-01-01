"""av cloud — optional sync of this repository to the cloud, off by default."""
from .core import *  # noqa: F401,F403
from .core import (current_output_mode, emit_json, ensure_repo, fail, load_config, load_pending_push,
                   remove_pending_push, save_config)
from av_engine import sync
from av_engine import remotes
from . import account_api

CLOUD = "cloud"


def _entry(cfg: dict) -> dict:
    return (cfg.get("remotes") or {}).get(CLOUD) or {}


def _pending(repo_root) -> int:
    return len([e for e in load_pending_push(repo_root) if e.get("remote") == CLOUD])


@click.group(name="cloud")
def cloud() -> None:
    """Cloud sync for this repository."""


@cloud.command(name="on")
@click.option("--account", "account_name", default=None, help="The cloud account (default: the active one).")
def on(account_name: str) -> None:
    """Keep a copy of this repository's commits in the cloud."""
    repo_root = ensure_repo()
    name, entry, token = account_api.account_token(account_name, "cloud on")
    me = account_api.call(entry["url"], "GET", "/api/account/me", token=token, command="cloud on")
    if not me.get("email_verified"):
        fail(None, "validation", "Confirm your email address first (check your inbox).", command="cloud on")
    cfg = load_config(repo_root)
    current = _entry(cfg)
    if current and current.get("url") != entry["url"]:
        fail(None, "validation", "A remote named 'cloud' already points elsewhere: `av remote remove cloud` first.",
             command="cloud on")
    if not current:
        cfg = remotes.add_remote(cfg, CLOUD, entry["url"])
    cfg["remotes"][CLOUD].update(account=name, sync=True)
    save_config(repo_root, cfg)
    if current_output_mode() == "json":
        emit_json(None, "cloud on", data={"account": name, "url": entry["url"]})
        return
    click.secho(f"Cloud sync is on ({entry['url']}). `av cloud sync` uploads the history now.", fg="green")


@cloud.command(name="off")
def off() -> None:
    """Stop uploading. The copy in the cloud stays."""
    repo_root = ensure_repo()
    cfg = load_config(repo_root)
    if _entry(cfg):
        cfg["remotes"][CLOUD]["sync"] = False
        save_config(repo_root, cfg)
    remove_pending_push(repo_root, {e["commit_hash"] for e in load_pending_push(repo_root)}, CLOUD)
    if current_output_mode() == "json":
        emit_json(None, "cloud off", data={"sync": False})
        return
    click.secho("Cloud sync is off. The cloud copy is kept.", fg="green")


@cloud.command(name="status")
def status() -> None:
    """Whether sync is on and what still waits for upload."""
    repo_root = ensure_repo()
    entry = _entry(load_config(repo_root))
    data = {"sync": bool(entry.get("sync")), "url": entry.get("url"), "account": entry.get("account"),
            "pending": _pending(repo_root)}
    if current_output_mode() == "json":
        emit_json(None, "cloud status", data=data)
        return
    click.echo(f"Cloud sync: {'on' if data['sync'] else 'off'}" + (f" ({data['url']}, {data['account']})" if data["url"] else ""))
    if data["pending"]:
        click.echo(f"  {data['pending']} commit(s) waiting for upload")


@cloud.command(name="sync")
def sync_cmd() -> None:
    """Upload everything the cloud does not have yet."""
    repo_root = ensure_repo()
    if not _entry(load_config(repo_root)).get("sync"):
        fail(None, "validation", "Cloud sync is off: `av cloud on` first.", command="cloud sync")
    data = sync.push_queued(repo_root, remote=CLOUD)
    if data["reachable"] is False:
        fail(None, "unreachable_queued", "The cloud is not reachable; the commits stay queued.", command="cloud sync")
    if current_output_mode() == "json":
        emit_json(None, "cloud sync", data=data)
        return
    click.secho(f"Uploaded {data['drained']} commit(s); {data['still_queued']} still waiting.", fg="green")
