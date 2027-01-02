"""av tag: immutable names for commits.

    av tag v1 [REV] [-m MSG] [--force]    create (annotated when -m is given)
    av tag --list [PATTERN]               list        (also: av tag list)
    av tag --delete NAME                  delete      (also: av tag delete NAME)
    av tag show NAME                      one tag, its annotation and signature status

A tag lives in `.av/refs/tags/<name>`; moving one needs `--force`, and a `policy` rule
(`av policy set 'tag:release/*' --protect-tag`) can forbid that. Tags sync with the
registry on `av push`/`pull`/`fetch`/`clone`; an offline tag is queued in
`.av/pending_tags`, never lost.
"""
from __future__ import annotations

import click

from av_cli import frame, output
from av_cli.core import ensure_repo

from .. import area, contracts


def _run(operation, request, command: str, **hooks):
    return frame.run(operation, request, repo=ensure_repo, command=command, **hooks)


class _TagGroup(click.Group):
    """`av tag NAME ...` means `av tag create NAME ...`; `--list`/`--delete` are aliases."""

    shorthand_flags = ("--list", "-l", "--delete", "-d")
    accepts_shorthand = True  # tests/test_docs_commands.py checks such a group's flags across its subcommands

    def parse_args(self, ctx, args):
        args = list(args)
        if args:
            first = args[0]
            if first in ("--list", "-l"):
                args[0] = "list"
            elif first in ("--delete", "-d"):
                args[0] = "delete"
            elif first not in self.list_commands(ctx) and first not in ("--help", "-h"):
                args.insert(0, "create")
        return super().parse_args(ctx, args)


@click.group(cls=_TagGroup)
def tag() -> None:
    """Create, list, show and delete tags."""


@tag.command("create")
@click.argument("name")
@click.argument("rev", required=False, default="HEAD")
@click.option("-m", "--message", default=None, help="Annotate the tag (stores tagger, time, message; signed when a key exists).")
@click.option("--force", "-f", is_flag=True, default=False, help="Move an existing tag.")
def tag_create(name: str, rev: str, message: str | None, force: bool) -> None:
    """Tag REV (default HEAD) as NAME."""
    waiting: list = []
    data = _run(area.CREATE_TAG, contracts.CreateTag(name, rev, message, force), "tag",
                waiting=lambda: waiting.append(True))
    if output.finish("tag", data):
        return
    verb = "Moved" if data["moved"] else "Tagged"
    click.secho(f"{verb} {name} -> {data['target'][:7]}" + (" (queued for push)" if waiting else ""), fg="green")


@tag.command("list")
@click.argument("pattern", required=False, default="*")
def tag_list(pattern: str) -> None:
    """List tags, optionally only those matching PATTERN (a glob)."""
    data = _run(area.LIST_TAGS, contracts.ListTags(pattern), "tag list")
    if output.finish("tag list", data):
        return
    for row in data["tags"]:
        click.echo(f"{row['name']}\t{row['target'][:7]}" + (f"\t{row['message']}" if row["message"] else ""))


@tag.command("delete")
@click.argument("name")
def tag_delete(name: str) -> None:
    """Delete tag NAME here and, when the registry is reachable, there."""
    data = _run(area.DELETE_TAG, contracts.OneName(name), "tag delete")
    if output.finish("tag delete", data):
        return
    click.secho(f"Deleted tag {name} (was {data['target'][:7]})", fg="green")


@tag.command("show")
@click.argument("name")
def tag_show(name: str) -> None:
    """Show tag NAME: annotation, signature status and the commit it names."""
    annotation: list = []
    data = _run(area.SHOW_TAG, contracts.OneName(name), "tag show", body=annotation.append)
    if output.finish("tag show", data):
        return
    click.secho(f"tag {name}", fg="yellow")
    if annotation:
        click.echo(f"Tagger: {data['tagger']}\nDate:   {data['time']}\nSignature: {data['signature']}\n\n    {data['message']}\n")
    click.echo(f"commit {data['target']}\n    {data['commit'].get('message') or ''}")
