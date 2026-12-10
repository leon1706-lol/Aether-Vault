"""Environment for tests that spawn `python -c` / `av` subprocesses.

A bare `os.environ` copy reaches the owner's real `~/.aether-vault` and, through a repo's
default `remote_url`, the live registry on localhost:8000 -- commits then really push and
leave `pending_push`. `tests/test_subprocess_isolation.py` fails any test file that spawns
one without passing `env=`.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

DEAD_REGISTRY = "http://127.0.0.1:1"

_DROPPED = (
    "AV_PROFILE", "AV_THREADS", "AV_STAGE_BUFFER_MB", "AV_STAGE_FUSED", "AV_STAGE_WORKERS",
    "AV_NATIVE_THREADS", "AV_TEST_WORKERS", "AV_REMOTE_URL", "AV_SERVER_URL", "AV_TOKEN",
    "AV_API_TOKEN", "AV_RUN_ID",
)


def subprocess_env(home: Path | str, **extra: str) -> dict[str, str]:
    """A copy of the environment pointing every user-level path at `home`, with the
    behaviour-changing `AV_*` variables dropped, the daemon and update check off, and the
    registry unreachable by default. `extra` wins over all of it."""
    env = {k: v for k, v in os.environ.items() if k not in _DROPPED}
    for var in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME"):
        env[var] = str(home)
    env.update(AV_NO_DAEMON="1", AV_NO_UPDATE_CHECK="1", AV_SERVER_URL=DEAD_REGISTRY)
    env.update(extra)
    return env


def point_at_dead_registry(repo: Path | str) -> None:
    """Rewrites the repo's `remote_url` to an unreachable address, so a commit made by a
    subprocess queues in `pending_push` instead of reaching a registry that happens to be up."""
    path = Path(repo) / ".av" / "config"
    cfg = json.loads(path.read_text(encoding="utf-8"))
    cfg["remote_url"] = DEAD_REGISTRY
    path.write_text(json.dumps(cfg, indent=2), encoding="utf-8", newline="\n")
