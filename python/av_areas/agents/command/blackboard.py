"""av blackboard: shared claims with authors and evidence that outlive any one event, resolved once settled."""
import click

from av_cli import frame, output
from av_cli.core import ensure_repo, fail

from .. import area, contracts


def _run(operation, request):
    return frame.run(operation, request, repo=ensure_repo)


@click.group()
def blackboard() -> None:
    """Durable shared claims with authors and evidence links."""


@blackboard.command("post")
@click.argument("claim")
@click.option("--evidence", "evidence_refs", multiple=True,
              help='"type:ref", e.g. "run:r123" or "commit:abcd1234" (repeatable).')
def blackboard_post(claim: str, evidence_refs: tuple) -> None:
    ensure_repo()
    evidence = []
    for raw in evidence_refs:
        kind, sep, ref = raw.partition(":")
        if not sep:
            fail(None, "validation", f'Malformed --evidence {raw!r} — expected "type:ref".')
        evidence.append({"type": kind, "ref": ref})
    body = _run(area.POST_CLAIM, contracts.PostClaim(claim, tuple(evidence)))
    if output.finish("blackboard post", body):
        return
    click.secho(f"Claim {body['id'][:8]} posted.", fg="green")


@blackboard.command("list")
@click.option("--status", type=click.Choice(["open", "resolved"]), default=None)
@click.option("--project", "project_id", default=None)
def blackboard_list(status: str | None, project_id: str | None) -> None:
    found = _run(area.LIST_CLAIMS, contracts.ListClaims(status, project_id))
    if output.finish("blackboard list", found):
        return
    for r in found["entries"]:
        click.echo(f"  [{r['status']:>8}] {r['id'][:8]}: {r['claim']} "
                   f"({len(r['evidence'])} evidence)")


@blackboard.command("resolve")
@click.argument("entry_id")
def blackboard_resolve(entry_id: str) -> None:
    answer = _run(area.RESOLVE_CLAIM, contracts.OneClaim(entry_id))
    if output.finish("blackboard resolve", answer):
        return
    click.secho(f"Claim {entry_id} resolved.", fg="green")
