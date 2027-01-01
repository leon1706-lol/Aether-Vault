"""av tag — immutable names for commits (V1.9.0).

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

from .core import *  # noqa: F401,F403 -- shared prelude (stdlib + helpers)
from .core import configured_remote, current_output_mode, emit_json, fail, load_config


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


def _signature_status(body: dict | None) -> str:
    if not body or not isinstance(body.get("signature"), dict):
        return "unsigned"
    from av_core.signing import SigningUnavailable, verify_signature

    try:
        ok, reason = verify_signature({**body})
    except SigningUnavailable:
        return "unverifiable"
    return "verified" if ok else f"invalid: {reason}"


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
    from av_engine.tags_sync import TagProtected, create_tag

    repo_root = ensure_repo()
    try:
        data = create_tag(repo_root, name, rev, message, force)
    except TagProtected as exc:
        fail(None, "policy_denied", exc.message, command="tag")
    if current_output_mode() == "json":
        emit_json(None, "tag", data=data)
        return
    verb = "Moved" if data["moved"] else "Tagged"
    # Without a remote the tag still waits in the queue, to go out with the first push; that is nothing to report.
    waiting = data["queued"] and configured_remote(load_config(repo_root)) is not None
    click.secho(f"{verb} {name} -> {data['target'][:7]}" + (" (queued for push)" if waiting else ""), fg="green")


@tag.command("list")
@click.argument("pattern", required=False, default="*")
def tag_list(pattern: str) -> None:
    """List tags, optionally only those matching PATTERN (a glob)."""
    from av_engine.tags_sync import list_tags

    rows = list_tags(ensure_repo(), pattern)
    if current_output_mode() == "json":
        emit_json(None, "tag list", data={"tags": rows})
        return
    for row in rows:
        click.echo(f"{row['name']}\t{row['target'][:7]}" + (f"\t{row['message']}" if row["message"] else ""))


@tag.command("delete")
@click.argument("name")
def tag_delete(name: str) -> None:
    """Delete tag NAME here and, when the registry is reachable, there."""
    from av_engine.tags_sync import delete_tag

    data = delete_tag(ensure_repo(), name)
    if current_output_mode() == "json":
        emit_json(None, "tag delete", data=data)
        return
    click.secho(f"Deleted tag {name} (was {data['target'][:7]})", fg="green")


@tag.command("show")
@click.argument("name")
def tag_show(name: str) -> None:
    """Show tag NAME: annotation, signature status and the commit it names."""
    from av_engine import refs as _refs
    from av_engine.handoff import load_commit

    repo_root = ensure_repo()
    info = _refs.read_tag(repo_root, name)
    if not info:
        fail(None, "validation", f"no tag named '{name}'", command="tag show")
    commit = load_commit(repo_root, info["target"]) or {}
    body = info["tag"]
    data = {"name": name, "target": info["target"], "annotated": info["annotated"], "object": info["object"],
            "tagger": (body or {}).get("tagger"), "time": (body or {}).get("time"),
            "message": (body or {}).get("message"), "signature": _signature_status(body),
            "commit": {"message": commit.get("message"), "author": commit.get("author"), "timestamp": commit.get("timestamp")}}
    if current_output_mode() == "json":
        emit_json(None, "tag show", data=data)
        return
    click.secho(f"tag {name}", fg="yellow")
    if body:
        click.echo(f"Tagger: {data['tagger']}\nDate:   {data['time']}\nSignature: {data['signature']}\n\n    {data['message']}\n")
    click.echo(f"commit {info['target']}\n    {commit.get('message', '')}")
