"""What is available here: installed software, this repository, its remote and the account."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path

from av_engine import editions, remote, repoformat
from av_engine.repo import configured_remote, find_repo_root, load_config

from .. import contracts


def driver_status_text() -> str:
    """AV Driver's state for this table. Reads its small state file; never imports or starts the Driver."""
    if importlib.util.find_spec("av_driver") is None:
        return 'Not installed (pip install "aether-vault-lite[driver]")'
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
    answer = remote.health(url)
    return {"url": url, "status": "unknown" if answer is None else "reachable",
            "version": None if answer is None else answer.get("version")}


def remote_driver_block(url: str) -> dict:
    """The `driver` block of the registry's /api/health; empty for a registry that does not publish one."""
    block = (remote.health(url) or {}).get("driver")
    return block if isinstance(block, dict) else {}


def account_layer() -> dict:
    from av_engine import accounts_store

    try:
        data = accounts_store.load()
        name, entry = accounts_store.get(data, None)
    except accounts_store.AccountError:
        return {"signed_in": False}
    return {"signed_in": True, "name": name, "kind": entry.get("kind"), "url": entry.get("url")}


def report(request: contracts.Nothing, context) -> dict:
    repo_root = context.root or find_repo_root()
    return {"edition": editions.current(), "software": software_layer(), "repository": repository_layer(repo_root),
            "remote": remote_layer(repo_root), "account": account_layer()}
