"""av comment: say something about a commit, run or promotion."""
import click

from av_cli import frame, output
from av_cli.core import ensure_repo

from .. import area, contracts


def _run(operation, request, command: str):
    return frame.run(operation, request, repo=ensure_repo, command=command)


@click.group()
def comment() -> None:
    """Comments on commits, runs and promotions."""


@comment.command(name="add")
@click.argument("target")
@click.argument("body")
@click.option("--kind", type=click.Choice(["commit", "run", "promotion"]), default="commit", show_default=True)
def comment_add(target: str, body: str, kind: str) -> None:
    """Say something about TARGET (a commit hash, run id or promotion event id). @name mentions a user."""
    data = _run(area.ADD_COMMENT, contracts.AddComment(target, body, kind), "comment add")
    output.finish("comment add", data, f"Comment {data['id']} added.")


@comment.command(name="list")
@click.argument("target", required=False)
@click.option("--resolved", is_flag=True, help="Include resolved comments.")
def comment_list(target: str | None, resolved: bool) -> None:
    """Open comments, of TARGET or of this project."""
    data = _run(area.LIST_COMMENTS, contracts.ListComments(target, resolved), "comment list")
    output.finish("comment list", data, "\n".join(
        f"{r['id']}  {r['target_kind']} {r['target_id'][:10]}  {r['author']}: {r['body']}"
        + ("  (resolved)" if r["resolved"] else "") for r in data["comments"]) or "No comments.")


@comment.command(name="resolve")
@click.argument("comment_id")
def comment_resolve(comment_id: str) -> None:
    """Mark a comment as dealt with."""
    data = _run(area.RESOLVE_COMMENT, contracts.OneComment(comment_id), "comment resolve")
    output.finish("comment resolve", data, "Resolved.")


@comment.command(name="feed")
@click.option("--limit", default=20, show_default=True, type=click.IntRange(1, 500))
def comment_feed(limit: int) -> None:
    """What happened in this project lately."""
    data = _run(area.COMMENT_FEED, contracts.CommentFeed(limit), "comment feed")
    lines = []
    for row in data["activity"]:
        detail = row["detail"] or {}
        text = f"{detail.get('author')}: {detail.get('body')}" if row["kind"] == "comment" else \
            detail.get("message") or detail.get("ref") or detail.get("action") or ""
        lines.append(f"{row['ts'][:16]}  {row['kind']:<10} {text}")
    output.finish("comment feed", data, "\n".join(lines) or "Nothing yet.")
