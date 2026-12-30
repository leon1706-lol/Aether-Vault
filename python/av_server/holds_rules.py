"""Legal hold decisions. Pure: the caller says which projects of one workspace are held."""
from __future__ import annotations


def may_remove(held: set[str], project: str | None) -> bool:
    """One project's data only when that project is not held. Data that names no project (audit records, a whole
    workspace) only when nothing is held."""
    return not held if project is None else project not in held


def may_release(has_reason: bool, setter: str, releaser: str, two_person: bool) -> bool:
    return has_reason and not (two_person and releaser == setter)
