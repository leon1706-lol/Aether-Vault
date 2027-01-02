"""What clone, pull and fetch share: which registry is asked, and its tags."""
from __future__ import annotations

from av_engine.repo import require_remote, resolve_remote


def remote_target(repo_root, cfg: dict, remote_name: str | None) -> tuple[str, str | None]:
    """(url, token) for `--remote NAME`; the default also honours a login, keyring or environment token."""
    if remote_name and remote_name != "origin":
        return resolve_remote(repo_root, cfg, remote=remote_name)
    require_remote(cfg)
    return resolve_remote(repo_root, cfg)


def receive_tags(repo_root, client, cfg: dict) -> list[str]:
    from av_engine.sync import receive_tags as receive

    return receive(repo_root, client, cfg)
