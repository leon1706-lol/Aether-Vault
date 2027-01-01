"""The branch policies of a repository (`.av/policies.json`), written by `av policy` and read by the tag sync."""
from __future__ import annotations

import json
from pathlib import Path

from .fsutil import atomic_write_text


def _policies_path(repo_root: Path) -> Path:
    return repo_root / ".av" / "policies.json"


def load_policies(repo_root: Path) -> dict:
    path = _policies_path(repo_root)
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def save_policies(repo_root: Path, policies: dict) -> None:
    atomic_write_text(_policies_path(repo_root), json.dumps(policies, indent=2, sort_keys=True))
