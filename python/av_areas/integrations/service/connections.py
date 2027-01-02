"""Named sign-ins to the systems a project is brought from or exported to. A secret goes in and never comes out."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from av_core.errors import AVError
from av_engine import accounts_store, logins
from av_integrations import remotes_io

from .. import contracts


def _guarded(work: Callable[[], Any]) -> Any:
    """Store and address problems become refusals."""
    try:
        return work()
    except accounts_store.AccountError as error:
        raise AVError("validation", str(error)) from error
    except remotes_io.SourceError as error:
        raise AVError("validation", str(error), {"reason": error.reason}) from error


def public(name: str, record: dict) -> dict:
    kept = record.get("reference") or ("stored, encrypted" if record.get("sealed") else "none")
    return {"name": name, "kind": record["kind"], "url": record.get("url", ""), "secret": kept,
            "options": record.get("options", {}), "allow_private": bool(record.get("allow_private"))}


def add(request: contracts.AddConnection, context) -> dict:
    def store() -> dict:
        if request.url.startswith(("http://", "https://")):
            remotes_io.check_endpoint(request.url, request.allow_private, bool(request.secret or request.reference))
        return accounts_store.add_connection(request.name, request.kind, request.url, secret=request.secret,
                                             reference=request.reference, options=request.options,
                                             allow_private=request.allow_private, replace=request.replace)

    return public(request.name, _guarded(store))


def listing(request: contracts.Nothing, context) -> dict:
    return {"connections": [public(name, record) for name, record in sorted(_guarded(accounts_store.connections).items())]}


def show(request: contracts.OneName, context) -> dict:
    return public(request.name, _guarded(lambda: accounts_store.connection(request.name)))


def probe(request: contracts.OneName, context) -> dict:
    def ask() -> dict:
        record = accounts_store.connection(request.name)
        secret = accounts_store.connection_secret(request.name)
        result = {"name": request.name, "secret_readable": True, "has_secret": bool(secret), "reachable": None}
        url = record.get("url", "")
        if url.startswith(("http://", "https://")):
            remotes_io.check_endpoint(url, bool(record.get("allow_private")), bool(secret))
            result["status"] = remotes_io.answers(url)
            result["reachable"] = True
        return result

    return _guarded(ask)


def remove(request: contracts.OneName, context) -> dict:
    _guarded(lambda: accounts_store.remove_connection(request.name))
    return {"removed": request.name}


def take_logins(request: contracts.ImportLogins, context) -> dict:
    """`context.extra["take"](login)`, when given, is asked for each sign-in that was not named."""
    found = {login.name: login for login in logins.find(Path(request.folder))}
    unknown = sorted(set(request.wanted) - set(found))
    if unknown:
        raise AVError("validation", f"no sign-in called {', '.join(unknown)} on this PC; "
                      "`av connection import --list` shows them")
    take = context.extra.get("take")
    taken, known = [], _guarded(accounts_store.connections)
    for name, login in found.items():
        if request.only_list or name in known:
            continue
        if name not in request.wanted and not (take and take(login)):
            continue
        _guarded(lambda login=login: accounts_store.add_connection(
            login.name, login.kind, login.url, reference=login.reference, options=login.options))
        taken.append(name)
    return {"logins": [{"name": name, "kind": login.kind, "title": login.title, "added": name in taken,
                        "already": name in known} for name, login in found.items()]}
