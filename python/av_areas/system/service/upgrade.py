"""Moving a repository's owner from AV Lite to AV Main. No repository is ever converted."""
from __future__ import annotations

from pathlib import Path

from av_engine import editions, repoformat
from av_engine.callsite import repository
from av_engine.repo import load_config, save_config

from .. import contracts
from . import edition


def report(repo_root: Path) -> dict:
    from av_engine.integrity import check

    config = load_config(repo_root)
    problem = repoformat.problem(config)
    found = repoformat.features(repo_root)
    objects = check(repo_root, quick=True, has_remote=bool(config.get("remote_url")))
    return {"edition": editions.current(), "main_installed": editions.main_installed(),
            "format": config.get("format", 1), "format_stamped": "format" in config,
            "readable": True, "writable": problem is None, "problem": problem, "features": found,
            "needs_main": [f["name"] for f in found if f["edition"] == "main"],
            "objects_present": not objects["missing"], "conversion_needed": False}


def check(request: contracts.Nothing, context) -> dict:
    return report(repository(context))


def apply(request: contracts.Nothing, context) -> dict:
    """`context.extra["install"]()` is asked when AV Main is missing; it installs it or ends the call."""
    repo_root = repository(context)
    changes = []
    if not editions.main_installed():
        context.extra["install"]()
        changes.append("installed AV Main")
    if editions.current() != "main":
        edition.store_setting("main")
        changes.append("selected AV Main")
    config = load_config(repo_root)
    if "format" not in config:
        config["format"] = repoformat.REPO_FORMAT
        save_config(repo_root, config)
        changes.append("recorded the repository format")
    return {"changes": changes, "conversion_needed": False}
