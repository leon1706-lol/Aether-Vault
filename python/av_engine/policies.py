"""The branch policies of a repository (`.av/policies.json`), written by `av policy` and read by the tag sync."""
from __future__ import annotations

from pathlib import Path

from .fsutil import atomic_write_json, read_json


#: The comparisons a rule may use, in policies, canaries and run branch rules.
OPERATORS = {
    "<": lambda a, b: a < b,
    "<=": lambda a, b: a <= b,
    ">": lambda a, b: a > b,
    ">=": lambda a, b: a >= b,
}


def _policies_path(repo_root: Path) -> Path:
    return repo_root / ".av" / "policies.json"


def load_policies(repo_root: Path) -> dict:
    return read_json(_policies_path(repo_root), {})


def save_policies(repo_root: Path, policies: dict) -> None:
    atomic_write_json(_policies_path(repo_root), policies, sort_keys=True)
