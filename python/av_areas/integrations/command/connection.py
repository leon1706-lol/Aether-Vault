"""`av connection`: named sign-ins to the systems a project is brought from or exported to. Secrets are typed at a prompt
or given as a reference, never as a flag value, and never printed."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import click

from av_cli import frame, output
from av_cli.core import current_output_mode, emit_json, fail

from .. import area, contracts


def _at_terminal() -> bool:
    from av_cli import ui

    return ui.can_ask()


def _run(operation, request, **hooks):
    return frame.run(operation, request, command="connection", **hooks)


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
            fail(None, "validation", "no terminal to ask at: use --secret-ref, --secret-stdin or --no-secret",
                 command="connection")
        secret = click.prompt("Secret", hide_input=True, default="", show_default=False)
    shown = _run(area.ADD_CONNECTION, contracts.AddConnection(name, kind, url, secret, reference, pairs,
                                                               allow_private, replace))
    if not output.finish("connection", shown):
        click.echo(f"Saved connection '{name}' ({kind}); secret: {shown['secret']}")


@connection.command("list")
def connection_list() -> None:
    """Every connection, without secrets."""
    rows = _run(area.LIST_CONNECTIONS, contracts.Nothing())["connections"]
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
    row = _run(area.SHOW_CONNECTION, contracts.OneName(name))
    if not output.finish("connection", row):
        for key, value in row.items():
            click.echo(f"{key}: {value}")


@connection.command("test")
@click.argument("name")
def connection_test(name: str) -> None:
    """Can the secret be read, is the address allowed, does it answer? The sign-in itself is checked at first use."""
    result = _run(area.TEST_CONNECTION, contracts.OneName(name))
    if not output.finish("connection", result):
        answered = {True: f"answers (HTTP {result.get('status')})", None: "not an http address, nothing asked"}[result["reachable"]]
        click.echo(f"{name}: secret {'readable' if result['has_secret'] else 'none'}; address {answered}")


@connection.command("import")
@click.option("--use-login", "wanted", multiple=True, metavar="NAME", help="Take this sign-in without being asked.")
@click.option("--list", "only_list", is_flag=True, help="Only say which sign-ins are there.")
def connection_import(wanted, only_list) -> None:
    """Use a sign-in another tool already keeps on this PC. The secret stays where it is."""
    ask = not wanted and not only_list and current_output_mode() != "json" and _at_terminal() and not os.environ.get("CI")

    def take(login) -> bool:
        return ask and click.confirm(f"Use the {login.title} sign-in on this PC?", default=False)

    rows = _run(area.IMPORT_LOGINS, contracts.ImportLogins(str(Path.cwd()), wanted, only_list), take=take)["logins"]
    if output.finish("connection", {"logins": rows}):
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
    removed = _run(area.REMOVE_CONNECTION, contracts.OneName(name))
    if not output.finish("connection", removed):
        click.echo(f"Removed connection '{name}'")
