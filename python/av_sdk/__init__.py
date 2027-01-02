"""av_sdk — the Python-first agent SDK for Aether-Vault (v1.2.0).

Design contract:
* Drives the SAME single commit path the CLI uses (core.commit_staged), so every
  guarantee — deterministic hashing, atomic writes, offline queueing, run tagging,
  scoped plugin semantics — applies identically. There is no second writer.
* Structured by construction: every call returns plain dicts (the same shapes as
  `av --output json`), raising SDKError(code, message) with codes matching the CLI's
  documented exit-code registry.
"""

from av_core import moved as _old_names

_old_names.install()  # the 1.16 module names still import

from typing import Any

from av_engine.sdk_errors import SDKError, error_from_code
from .repo import Repo

__all__ = ["Migration", "Repo", "SDKError", "error_from_code"]


def __getattr__(name: str) -> Any:
    """`Migration` is loaded when asked for: the migration engine is not part of an ordinary SDK start."""
    if name == "Migration":
        from .migration import Migration

        return Migration
    raise AttributeError(f"module 'av_sdk' has no attribute '{name}'")
