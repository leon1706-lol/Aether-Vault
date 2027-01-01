"""Makes the Migration Integrity Certificate from the manifest and the results of the independent check, signs it with
a key that is not the repository's, and looks its commits up again. Checking is `av_plugin_sdk.certificate`."""
from __future__ import annotations

import html
import json
import secrets
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from av_core import signing
from av_engine import fsutil
from av_engine import casobj
from av_engine import refs
from av_plugin_sdk import certificate as checker

from .manifest import Manifest

#: said on the page and in the docs, in these words
WORDING = ("This certificate records what was compared and what was found. It is signed by the person or "
           "organisation named here. It is not a certification by an independent authority.")
#: a migration in one of these states gets a certificate
ISSUED_FOR = frozenset({"finalised"})


def key_folder() -> Path:
    """Where the personal signing key lives; a repository does not start signing commits because of it."""
    folder = fsutil.USER_CONFIG_DIR / "certificate"
    if not signing.has_signing_key(folder):
        signing.generate_keypair(folder)
    return folder


def fingerprint_of(folder: Path) -> str:
    return signing.fingerprint(signing.public_key_path(folder).read_bytes())


class _Names:
    """Values that may be hidden later: the signed body holds `#n` and what each must hash to."""

    def __init__(self) -> None:
        self.shown: dict[str, dict[str, str]] = {}
        self.commitments: dict[str, str] = {}

    def __call__(self, value: str) -> str:
        label, salt = f"#{len(self.shown) + 1}", secrets.token_hex(16)
        self.shown[label] = {"value": value, "salt": salt}
        self.commitments[label] = checker.commitment(salt, value)
        return label


def build(facts: Mapping[str, Any], manifest: Manifest, *, signer: str, keys: Path | None = None) -> dict[str, Any]:
    """A signed certificate. `facts` holds `state`, `source`, `target`, `plan_hash`, `options`, `versions`, `times`,
    `approvals`, `conversions`, `hash_methods`, `checked_how`, `open`, `exceptions` and the three answers as
    `{"done", "total"}` under `transfer`, `verification` and `meaning`."""
    if facts["state"] not in ISSUED_FOR:
        raise ValueError(f"a {facts['state']} migration gets no certificate")
    names = _Names()
    source, target = dict(facts["source"]), dict(facts["target"])
    for part in (source, target):
        for key in ("address", "project"):
            if part.get(key):
                part[key] = names(part[key])
    points = {key: [{**point, **({"item": names(point["item"])} if point.get("item") else {})}
                    for point in facts[key]] for key in ("open", "exceptions")}
    answers = {name: dict(facts[name]) for name in checker.ANSWERS}
    folder = keys or key_folder()
    body: dict[str, Any] = {
        "source": source, "target": target,
        "manifest": {"roots": manifest.roots(salted=True), "counts": manifest.counts(),
                     "plain_root": names(manifest.plain_root())},
        "hash_methods": list(facts["hash_methods"]), "conversions": dict(facts["conversions"]),
        "checked_how": facts["checked_how"], **answers, **points,
        "result": checker.result_of([(a["done"], a["total"]) for a in answers.values()], len(points["open"]),
                                    len(points["exceptions"])),
        "plan_hash": facts["plan_hash"], "options": dict(facts["options"]),
        "approvals": [names(person) for person in facts["approvals"]],
        "versions": dict(facts["versions"]), "times": dict(facts["times"]),
        "signer": {"name": signer, "fingerprint": fingerprint_of(folder)},
    }
    body["commitments"] = names.commitments
    return _signed(body, names.shown, folder)


def _signed(body: dict[str, Any], shown: Mapping[str, Any], folder: Path) -> dict[str, Any]:
    signature = casobj.sign_object(body, folder)
    if signature is None:
        raise signing.SigningUnavailable("no signature could be made: install `aether-vault[sign]`")
    return {"certificate_version": checker.VERSION, "body": body, "names": dict(shown), "signature": signature}


def withdraw(document: Mapping[str, Any], at: str, keys: Path | None = None) -> dict[str, Any]:
    """The same certificate marked as withdrawn, after a rollback."""
    folder = keys or key_folder()
    body = {**document["body"], "withdrawn": {"at": at},
            "signer": {**document["body"]["signer"],
                       "fingerprint": signing.fingerprint(signing.public_key_path(folder).read_bytes())}}
    return _signed(body, document["names"], folder)


def hide_names(document: Mapping[str, Any]) -> dict[str, Any]:
    """Without paths, people and addresses; the signature and every root stay valid."""
    return {**document, "names": {}}


def shown(document: Mapping[str, Any], value: str) -> str:
    entry = document.get("names", {}).get(value)
    return str(entry["value"]) if entry else "(hidden)" if value.startswith("#") else value


def missing_in(body: Mapping[str, Any], repo_root: Path) -> list[str]:
    """What the certificate lists as written that the repository no longer holds: its branches and tags where they
    were left, and the whole history below them."""
    listed = body["target"].get("refs", {})
    gone = []
    for name, commit in listed.items():
        path = repo_root / ".av" / name
        now = path.read_text(encoding="utf-8").strip() if path.is_file() else ""
        if now != commit:
            gone.append(f"{name} {'is missing' if not now else 'has moved to ' + now[:12]}")
    seen: set[str] = set()
    waiting = list(listed.values())
    while waiting:
        commit = waiting.pop()
        if commit in seen:
            continue
        seen.add(commit)
        try:
            data = json.loads((repo_root / ".av" / "commits" / f"{commit}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            gone.append(f"commit {commit[:12]} is missing")
            continue
        waiting += refs.commit_parents(data)
    return gone


def page(document: Mapping[str, Any]) -> str:
    """One readable HTML page: result, exceptions, numbers and fingerprint."""
    body = document["body"]

    def row(label: str, value: object) -> str:
        return f"<tr><th>{html.escape(label)}</th><td>{html.escape(str(value))}</td></tr>"

    def points(title: str, found: Sequence[Mapping[str, str]]) -> str:
        if not found:
            return ""
        items = "".join(f"<li>{html.escape(shown(document, p.get('item', '')))} "
                        f"{html.escape(p['reason'])}</li>" for p in found)
        return f"<h2>{title}</h2><ul>{items}</ul>"

    result = "Complete" if body["result"] == checker.COMPLETE else "Complete with exceptions"
    rows = [row("Source", f"{body['source'].get('platform', '')} "
                          f"{shown(document, body['source'].get('address', ''))}")]
    rows += [row(name.capitalize(), f"{body[name]['done']} of {body[name]['total']}") for name in checker.ANSWERS]
    rows += [row(section.capitalize(), count) for section, count in body["manifest"]["counts"].items()]
    rows += [row("Checked", body["checked_how"]), row("Signed by", body["signer"]["name"]),
             row("Key fingerprint", body["signer"]["fingerprint"])]
    if body.get("withdrawn"):
        rows.append(row("Withdrawn", body["withdrawn"]["at"]))
    return ("<!doctype html><meta charset=\"utf-8\"><title>Migration Integrity Certificate</title>"
            "<style>body{font:16px/1.5 system-ui,sans-serif;max-width:48rem;margin:2rem auto;padding:0 1rem}"
            "th{text-align:left;padding-right:2rem;vertical-align:top}</style>"
            f"<h1>Migration Integrity Certificate</h1><p><strong>{result}</strong></p>"
            f"{points('Exceptions', body['exceptions'])}{points('Open points', body['open'])}"
            f"<table>{''.join(rows)}</table><p>{html.escape(WORDING)}</p>\n")
