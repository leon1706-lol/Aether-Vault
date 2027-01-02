"""The notes about a project's code dependencies that Obsidian opens."""
from __future__ import annotations

from av_engine.callsite import repository

from .. import contracts


def write(request: contracts.CodeGraph, context) -> dict:
    """Written on the first call and on `update`; `context.extra["announce"](folder)`, when given, is told first."""
    root = repository(context)
    folder = root / "Aether-Graph"
    generated = request.update or not folder.exists()
    if generated:
        announce = context.extra.get("announce")
        if announce:
            announce(folder)
        folder.mkdir(exist_ok=True)
        from .graph import generate_full_graph

        generate_full_graph(root, folder)
    return {"vault_dir": str(folder.resolve()), "generated": generated}
