"""`av_engine.remote.administer` for the remote-administration commands (tenant, user, role and the like)."""
from __future__ import annotations

from av_core.errors import AVError
from av_engine import remote

from . import online
from .core import fail


def call(repo_root, command: str, method: str, path: str, *, json_body=None, params=None, missing: str = "Not found."):
    """One admin request: returns the JSON body, or exits through `fail` with the documented code."""
    try:
        return remote.administer(online.registry(repo_root), method, path, what=command, json=json_body,
                                 params=params, missing=missing)
    except AVError as refusal:
        fail(None, refusal.code, refusal.message, command=command)
