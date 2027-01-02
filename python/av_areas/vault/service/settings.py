"""The repository's own settings (`.av/config`) and the two files that steer staging."""
from __future__ import annotations

from av_engine.callsite import repository
from av_engine.objstore import repo_compresses
from av_engine.repo import load_config, save_config

from .. import contracts

AVIGNORE_TEMPLATE = """\
# Aether-Vault ignore patterns — one glob per line, # for comments.
# Examples (uncomment or add your own):
# venv/
# __pycache__/
# node_modules/
# *.log
"""


def show(request: contracts.Nothing, context) -> dict:
    from av_engine import blocklist

    cfg = load_config(repository(context))
    return {
        "lfs_threshold_mb": cfg.get("lfs_threshold_mb"),
        "remote_url": cfg.get("remote_url"),
        "project_name": cfg.get("project_name"),
        "project_id": cfg.get("project_id"),
        "compression": "on" if repo_compresses(cfg) else "off",
        "author": cfg.get("author"),
        "blocklists": "on" if blocklist.enabled(cfg.get("blocklists")) else "off",
    }


def change(request: contracts.ChangeSettings, context) -> dict:
    """Stores what was given and returns it; a first remote URL also adopts the remote."""
    root = repository(context)
    cfg = load_config(root)
    changed = {}
    if request.lfs_threshold_mb is not None:
        cfg["lfs_threshold_mb"] = changed["lfs_threshold_mb"] = request.lfs_threshold_mb
    first_remote = bool(request.remote_url) and not cfg.get("remote_url")
    if request.remote_url is not None:
        cfg["remote_url"] = changed["remote_url"] = request.remote_url
    if request.project_name is not None:
        cfg["project_name"] = changed["project_name"] = request.project_name
    if request.compression is not None:
        cfg["compress"] = changed["compression"] = request.compression
    if request.author is not None:
        cfg["author"] = changed["author"] = request.author.strip()
    if request.blocklists is not None:
        cfg["blocklists"] = changed["blocklists"] = request.blocklists
    save_config(root, cfg)
    if first_remote:
        from av_engine.sync import adopt_remote

        adopt_remote(root)
    return {"changed": changed}


def write_templates(request: contracts.WriteTemplates, context) -> dict:
    """An existing file is never overwritten."""
    from av_engine.attributes import ATTRIBUTES_TEMPLATE

    root = repository(context)
    wanted = ((request.avignore, "avignore", AVIGNORE_TEMPLATE), (request.avattributes, "avattributes", ATTRIBUTES_TEMPLATE))
    result = {}
    for asked, key, template in wanted:
        if not asked:
            continue
        path = root / f".{key}"
        if path.exists():
            result[key] = "already_exists"
        else:
            path.write_text(template, encoding="utf-8")
            result[key] = "written"
    return {"generated": result}
