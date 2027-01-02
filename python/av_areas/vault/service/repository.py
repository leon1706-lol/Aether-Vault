"""Making a repository."""
from __future__ import annotations

from av_engine import repo

from .. import contracts


def create(request: contracts.InitRepository, context) -> dict:
    repo._init_repo_structure(request.root, {
        "login_mode": request.login_mode,
        **({} if request.compress is None else {"compress": "on" if request.compress else "off"})})
    return {"path": str(request.root / ".av")}
