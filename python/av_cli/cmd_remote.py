"""av remote — named registries for a repo (V1.9.0). `origin` is the repo's own
`remote_url`; others live under `remotes` in `.av/config`. `push`/`pull`/`fetch`/`clone`
take `--remote NAME`."""

import click

from av_engine import remotes as _remotes
from av_engine.pending import load_pending_push
from av_engine.repo import resolve_remote

from .core import current_output_mode, emit_json, ensure_repo, fail, load_config, save_config


def _apply(command: str, change):
    repo_root = ensure_repo()
    cfg = load_config(repo_root)
    try:
        new_cfg = change(cfg)
    except _remotes.RemoteConfigError as exc:
        fail(None, "validation", str(exc), command=command)
    save_config(repo_root, new_cfg)
    if new_cfg.get("remote_url") and not cfg.get("remote_url"):
        from av_engine.sync import adopt_remote

        adopt_remote(repo_root)
    return new_cfg


def _rows(cfg: dict) -> list[dict]:
    return [{"name": n, "url": r["url"], "default": n == _remotes.ORIGIN} for n, r in _remotes.list_remotes(cfg).items()]


@click.group(invoke_without_command=True)
@click.pass_context
def remote(ctx) -> None:
    """Manage named registries (origin is the repo's own)."""
    if ctx.invoked_subcommand is None:
        ctx.invoke(remote_list)


@remote.command("list")
def remote_list() -> None:
    """List remotes (origin first)."""
    cfg = load_config(ensure_repo())
    rows = _rows(cfg)
    if current_output_mode() == "json":
        emit_json(None, "remote list", data={"remotes": rows})
        return
    for row in rows:
        click.echo(f"{row['name']}\t{row['url']}")


@remote.command("add")
@click.argument("name")
@click.argument("url")
def remote_add(name: str, url: str) -> None:
    """Add a remote NAME at URL."""
    cfg = _apply("remote add", lambda c: _remotes.add_remote(c, name, url))
    if current_output_mode() == "json":
        emit_json(None, "remote add", data={"added": name, "url": _remotes.get_remote(cfg, name)["url"]})
        return
    click.secho(f"Added remote '{name}'", fg="green")


@remote.command("remove")
@click.argument("name")
def remote_remove(name: str) -> None:
    """Remove remote NAME (origin cannot be removed)."""
    _apply("remote remove", lambda c: _remotes.remove_remote(c, name))
    if current_output_mode() == "json":
        emit_json(None, "remote remove", data={"removed": name})
        return
    click.secho(f"Removed remote '{name}'", fg="green")


@remote.command("rename")
@click.argument("old")
@click.argument("new")
def remote_rename(old: str, new: str) -> None:
    """Rename remote OLD to NEW."""
    _apply("remote rename", lambda c: _remotes.rename_remote(c, old, new))
    if current_output_mode() == "json":
        emit_json(None, "remote rename", data={"renamed": old, "to": new})
        return
    click.secho(f"Renamed remote '{old}' to '{new}'", fg="green")


@remote.command("set-url")
@click.argument("name")
@click.argument("url")
@click.option("--allow-insecure-auth", is_flag=True,
              help="Send your access token to this remote even over plain http (a trusted network only).")
def remote_set_url(name: str, url: str, allow_insecure_auth: bool) -> None:
    """Point remote NAME at URL (origin updates the repo's own remote_url)."""
    cfg = _apply("remote set-url", lambda c: _remotes.set_url(c, name, url, allow_insecure_auth))
    if allow_insecure_auth and current_output_mode() != "json":
        click.secho("Anyone on the network between you and this remote can read the token.", fg="yellow")
    if current_output_mode() == "json":
        emit_json(None, "remote set-url", data={"name": name, "url": _remotes.get_remote(cfg, name)["url"]})
        return
    click.secho(f"Remote '{name}' now points at {_remotes.get_remote(cfg, name)['url']}", fg="green")


@remote.command("show")
@click.argument("name")
def remote_show(name: str) -> None:
    """Show remote NAME and whether its registry answers."""
    from av_engine.client import VaultClient

    repo_root = ensure_repo()
    cfg = load_config(repo_root)
    try:
        info = _remotes.get_remote(cfg, name)
    except _remotes.RemoteConfigError as exc:
        fail(None, "validation", str(exc), command="remote show")
    url, token = resolve_remote(repo_root, cfg, remote=name)
    reachable = VaultClient(url, token).server_available()
    pending = [e for e in load_pending_push(repo_root) if (e.get("remote") or "origin") == name]
    data = {**info, "default": name == _remotes.ORIGIN, "reachable": reachable, "pending_push": len(pending)}
    if current_output_mode() == "json":
        emit_json(None, "remote show", data=data)
        return
    click.echo(f"* remote {name}\n  URL: {info['url']}\n  reachable: {'yes' if reachable else 'no'}\n  pending push: {len(pending)}")
