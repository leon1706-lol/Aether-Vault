"""One definition of a valid ref name, shared by the CLI (branches, tags) and the registry.

Lives in `av_server` because the server package never imports `av_cli`; the CLI imports it.

Ref names become filesystem paths locally and in the registry's legacy file store, so the
rule is about path safety first: no traversal, no control characters, no empty or dotted-
leading components.
"""
from __future__ import annotations

import re

_ALLOWED = re.compile(r"^[A-Za-z0-9._/-]+$")
MAX_REF_NAME = 200


def ref_name_problem(name: str) -> str | None:
    """Why `name` is not a valid ref name, or None when it is."""
    if not name:
        return "empty"
    if len(name) > MAX_REF_NAME:
        return "too long"
    if "\\" in name:
        return "backslash"
    if any(ord(c) < 32 or ord(c) == 127 for c in name):
        return "control character"
    if not _ALLOWED.match(name):
        return "characters outside A-Z a-z 0-9 . _ - /"
    if name.startswith("/") or name.endswith("/") or "//" in name:
        return "empty path component"
    if ".." in name:
        return "contains '..'"
    for part in name.split("/"):
        if part.startswith(".") or part.endswith(".lock"):
            return "component starts with '.' or ends with '.lock'"
    return None


def validate_ref_name(name: str) -> str:
    """`name` unchanged when valid, else ValueError naming the problem."""
    problem = ref_name_problem(name)
    if problem:
        raise ValueError(f"invalid ref name {name!r}: {problem}")
    return name
