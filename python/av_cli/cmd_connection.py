"""`av connection`: named sign-ins to the systems a project is brought from or exported to. Secrets are typed at a prompt
or given as a reference, never as a flag value, and never printed."""
from __future__ import annotations

import os
import sys
from pathlib import Path

from .core import *  # noqa: F401,F403 -- shared prelude (stdlib + helpers)
from .core import current_output_mode, emit_json, fail


def _public(name: str, record: dict) -> dict:
    kept = record.get("reference") or ("stored, encrypted" if record.get("sealed") else "none")
    return {"name": name, "kind": record["kind"], "url": record.get("url", ""), "secret": kept,
            "options": record.get("options", {}), "allow_private": bool(record.get("allow_private"))}


def _at_terminal() -> bool:
    from . import ui

    return ui.can_ask()


def _guard(action):
    """Store and address problems become the usual error envelope."""
    from av_engine import accounts_store
    from av_integrations import remotes_io

    try:
        return action()
    except accounts_store.AccountError as exc:
        fail(None, "validation", str(exc), command="connection")
    except remotes_io.SourceError as exc:
        fail(None, "validation", str(exc), command="connection", data={"reason": exc.reason})


@click.group()
def connection() -> None:
    """Sign-ins to other systems: add, import, list, show, test, remove."""


@connection.command("add")
@click.argument("name")
@click.option("--kind", required=True, help="What it connects to, such as s3, mlflow, huggingface or github.")
@click.option("--url", default="", help="Address of the service, when it is not the usual one.")
@click.option("--secret-ref", "reference", default="", help="Where the secret is: env:NAME, file:PATH or command:PROGRAM ARGS.")
@click.option("--secret-stdin", is_flag=True, help="Read the secret from the first line of standard input.")
@click.option("--no-secret", is_flag=True, help="The service needs no sign-in, or uses the one of its own tool.")
@click.option("--option", "options", multiple=True, metavar="KEY=VALUE", help="Further setting, such as region=eu-central-1.")
@click.option("--allow-private", is_flag=True, help="The address is inside your own network.")
@click.option("--replace", is_flag=True, help="Change a connection that already exists.")
def connection_add(name, kind, url, reference, secret_stdin, no_secret, options, allow_private, replace) -> None:
    """Store a connection under NAME."""
    from av_engine import accounts_store
    from av_integrations import remotes_io

    pairs = dict(item.partition("=")[::2] for item in options)
    if any("=" not in item for item in options):
        fail(None, "validation", "--option is written KEY=VALUE", command="connection")
    if sum(bool(x) for x in (reference, secret_stdin, no_secret)) > 1:
        fail(None, "validation", "use one of --secret-ref, --secret-stdin and --no-secret", command="connection")
    secret = ""
    if secret_stdin:
        secret = sys.stdin.readline().rstrip("\r\n")
    elif not reference and not no_secret:
        if current_output_mode() == "json" or not _at_terminal():
            fail(None, "validation", "no terminal to ask at: use --secret-ref, --secret-stdin or --no-secret", command="connection")
        secret = click.prompt("Secret", hide_input=True, default="", show_default=False)

    def store() -> dict:
        if url.startswith(("http://", "https://")):
            remotes_io.check_endpoint(url, allow_private, bool(secret or reference))
        return accounts_store.add_connection(name, kind, url, secret=secret, reference=reference, options=pairs,
                                             allow_private=allow_private, replace=replace)

    shown = _public(name, _guard(store))
    if current_output_mode() == "json":
        emit_json(None, "connection", shown)
    else:
        click.echo(f"Saved connection '{name}' ({kind}); secret: {shown['secret']}")


@connection.command("list")
def connection_list() -> None:
    """Every connection, without secrets."""
    from av_engine import accounts_store

    rows = [_public(name, record) for name, record in sorted(_guard(accounts_store.connections).items())]
    if current_output_mode() == "json":
        emit_json(None, "connection", {"connections": rows})
    elif not rows:
        click.echo("No connections. Add one with `av connection add NAME --kind KIND`.")
    else:
        for row in rows:
            click.echo(f"{row['name']:<20} {row['kind']:<12} {row['url'] or '(default address)'}")


@connection.command("show")
@click.argument("name")
def connection_show(name: str) -> None:
    """One connection, without its secret."""
    from av_engine import accounts_store

    row = _public(name, _guard(lambda: accounts_store.connection(name)))
    if current_output_mode() == "json":
        emit_json(None, "connection", row)
    else:
        for key, value in row.items():
            click.echo(f"{key}: {value}")


@connection.command("test")
@click.argument("name")
def connection_test(name: str) -> None:
    """Can the secret be read, is the address allowed, does it answer? The sign-in itself is checked at first use."""
    from av_engine import accounts_store
    from av_integrations import remotes_io

    def probe() -> dict:
        record = accounts_store.connection(name)
        secret = accounts_store.connection_secret(name)
        result = {"name": name, "secret_readable": True, "has_secret": bool(secret), "reachable": None}
        url = record.get("url", "")
        if url.startswith(("http://", "https://")):
            remotes_io.check_endpoint(url, bool(record.get("allow_private")), bool(secret))
            import requests

            try:  # without the secret and without following anywhere: only whether something answers
                result["status"] = requests.get(url, timeout=10, allow_redirects=False, stream=True).status_code
                result["reachable"] = True
            except requests.RequestException as exc:
                raise remotes_io.SourceError("unavailable", f"no answer from {url} ({type(exc).__name__})") from exc
        return result

    result = _guard(probe)
    if current_output_mode() == "json":
        emit_json(None, "connection", result)
    else:
        answered = {True: f"answers (HTTP {result.get('status')})", None: "not an http address, nothing asked"}[result["reachable"]]
        click.echo(f"{name}: secret {'readable' if result['has_secret'] else 'none'}; address {answered}")


@connection.command("import")
@click.option("--use-login", "wanted", multiple=True, metavar="NAME", help="Take this sign-in without being asked.")
@click.option("--list", "only_list", is_flag=True, help="Only say which sign-ins are there.")
def connection_import(wanted, only_list) -> None:
    """Use a sign-in another tool already keeps on this PC. The secret stays where it is."""
    from av_engine import logins
    from av_engine import accounts_store

    found = {login.name: login for login in logins.find(Path.cwd())}
    unknown = sorted(set(wanted) - set(found))
    if unknown:
        fail(None, "validation", f"no sign-in called {', '.join(unknown)} on this PC; `av connection import --list` shows them",
             command="connection")
    ask = not wanted and not only_list and current_output_mode() != "json" and _at_terminal() and not os.environ.get("CI")
    taken, known = [], _guard(accounts_store.connections)
    for name, login in found.items():
        if only_list or name in known:
            continue
        if name not in wanted and not (ask and click.confirm(f"Use the {login.title} sign-in on this PC?", default=False)):
            continue
        _guard(lambda login=login: accounts_store.add_connection(
            login.name, login.kind, login.url, reference=login.reference, options=login.options))
        taken.append(name)
    rows = [{"name": name, "kind": login.kind, "title": login.title, "added": name in taken,
             "already": name in known} for name, login in found.items()]
    if current_output_mode() == "json":
        emit_json(None, "connection", {"logins": rows})
        return
    if not rows:
        click.echo("No sign-in of a supported tool was found on this PC.")
    for row in rows:
        state = "added" if row["added"] else "already a connection" if row["already"] else "not added"
        click.echo(f"{row['name']:<24} {row['title']:<40} {state}")
    if not only_list and not ask and not wanted and any(not r["already"] for r in rows):
        click.echo("Nothing is taken without a question: add --use-login NAME.")


@connection.command("remove")
@click.argument("name")
def connection_remove(name: str) -> None:
    """Forget a connection. The other system's own sign-in is not touched."""
    from av_engine import accounts_store

    _guard(lambda: accounts_store.remove_connection(name))
    if current_output_mode() == "json":
        emit_json(None, "connection", {"removed": name})
    else:
        click.echo(f"Removed connection '{name}'")
