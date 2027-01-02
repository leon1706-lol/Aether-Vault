"""The recorded software environment a commit can point at."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path


ENV_SNAPSHOT_RELPATH = ".av/env_snapshot.json"


def env_snapshot_file(repo_root: Path) -> Path:
    return repo_root / ".av" / "env_snapshot.json"


def canonical_env_bytes(snap: dict) -> bytes:
    """Canonical bytes of an env snapshot: sorted-keys JSON minus volatile fields.
    `snapshot_version: 2` hashes ONLY `snap["env"]` (python, pins, seeds, ...) --
    machine-specific `snap["observed"]` context is deliberately excluded, so two
    genuinely-equivalent environments on different machines produce the SAME id. Legacy
    (no version, or version 1) snapshots hash minus `captured_at` only, for backward compat."""
    if snap.get("snapshot_version") == 2 and isinstance(snap.get("env"), dict):
        canon = {"snapshot_version": 2, "env": snap["env"]}
    else:
        canon = {k: v for k, v in snap.items() if k not in ("captured_at",)}
    return json.dumps(canon, sort_keys=True, separators=(",", ":")).encode("utf-8")


def env_snapshot_id(snap: dict) -> str:
    """Content-addressed id of an env snapshot (sha256 over its canonical bytes)."""
    return hashlib.sha256(canonical_env_bytes(snap)).hexdigest()


def load_env_snapshot(repo_root: Path) -> tuple[str, dict] | None:
    """(id, snapshot) from .av/env_snapshot.json, or None when absent/corrupt."""
    path = env_snapshot_file(repo_root)
    if not path.exists():
        return None
    try:
        snap = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(snap, dict):
            return None
        return env_snapshot_id(snap), snap
    except (OSError, ValueError):
        return None
