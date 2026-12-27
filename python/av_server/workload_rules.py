"""Who may exchange a cluster token, and what the credential made from it may ask for (Lean model: `DriverWorkload`)."""
from __future__ import annotations

# what a request is for
OTHER, REF, COMMIT, OBJECT, INFO = range(5)
LEEWAY_S = 30


def may_exchange(issuer_known: bool, audience_ok: bool, namespace_ok: bool, account_ok: bool, now: int, expires: int) -> bool:
    return issuer_known and audience_ok and namespace_ok and account_ok and now < expires + LEEWAY_S


def may_request(reading: bool, kind: int, project_ok: bool, commit_granted: bool, in_commit: bool) -> bool:
    """A workload credential only reads: facts about itself, its project's refs and commits, and objects of a commit of
    that project which really holds them."""
    if not reading:
        return False
    if kind == INFO:
        return True
    if kind in (REF, COMMIT):
        return project_ok
    return kind == OBJECT and commit_granted and in_commit
