"""The per-project kill switch as a caller sees it: is the project frozen, and may a promotion or a self-edit go on."""
from __future__ import annotations

from pathlib import Path

from av_core.errors import AVError
from av_core.freeze_gate import frozen_blocks

from . import remote
from .repo import load_config


def project_frozen(repo_root: Path) -> tuple[bool, str | None]:
    """(frozen, reason) for this repository's project. An unreachable registry or a repository without a configuration
    counts as not frozen: the freeze is an online gate and must not become a new offline hazard."""
    try:
        cfg = load_config(repo_root)
        client = remote.registry(repo_root)
        if not client.server_available():
            return False, None
        resp = remote.send(client, "get", f"/api/freeze/{cfg['project_id']}", timeout=5)
        if resp.status_code != 200:
            return False, None
        body = resp.json()
        return bool(body.get("frozen")), body.get("reason")
    except Exception:
        return False, None


def refuse_if_frozen(repo_root: Path) -> None:
    """Called first by every promotion and self-edit; raises `frozen` (exit 18) while the project is frozen."""
    frozen, reason = project_frozen(repo_root)
    if frozen_blocks(frozen, "promote"):
        raise AVError("frozen", f"Project is frozen ({reason or 'no reason given'}) — promotions and self-edits are "
                                "paused. `av improver rollback` and `av freeze off` still work. See `av freeze status`.")
