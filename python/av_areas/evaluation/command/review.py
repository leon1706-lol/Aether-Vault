"""av review / av critique — the reviewer gate + structured objections (v1.3.1, RSI R4:
todo.md H.34/H.35).

A review targets either a change set or an improver version (`--target-type`); the
server rejects a self-review (the target's own proposer) and requires the `review`
scope. `av improver promote`'s `require_review` gate checks
`GET /api/reviews?target_type=improver&target_id=<candidate>` directly.
"""
import click

from av_cli import frame, output
from av_cli.cmd_critique import critique, critique_add, critique_list, critique_resolve, critique_waive  # noqa: F401
from av_cli.core import ensure_repo

from .. import area, contracts

_TARGET_TYPES = ("change_set", "improver")


def _run(operation, request):
    return frame.run(operation, request, repo=ensure_repo)


@click.group()
def review() -> None:
    """The reviewer gate: approve/reject a change set or an improver version."""


def _submit(target_type: str, target_id: str, decision: str, comment: str | None) -> None:
    body = _run(area.SUBMIT_REVIEW, contracts.SubmitReview(target_id, decision, target_type, comment))
    if output.finish("review", body):
        return
    click.secho(f"Review recorded: {decision} ({body['id'][:8]})",
               fg="green" if decision == "approve" else "yellow")


@review.command("approve")
@click.argument("target_id")
@click.option("--target-type", type=click.Choice(_TARGET_TYPES), default="improver", show_default=True)
@click.option("--comment", default=None)
def review_approve(target_id: str, target_type: str, comment: str | None) -> None:
    _submit(target_type, target_id, "approve", comment)


@review.command("reject")
@click.argument("target_id")
@click.option("--target-type", type=click.Choice(_TARGET_TYPES), default="improver", show_default=True)
@click.option("--comment", default=None)
def review_reject(target_id: str, target_type: str, comment: str | None) -> None:
    _submit(target_type, target_id, "reject", comment)


@review.command("list")
@click.option("--target-type", type=click.Choice(_TARGET_TYPES), default=None)
@click.option("--target", "target_id", default=None)
def review_list(target_type: str | None, target_id: str | None) -> None:
    found = _run(area.LIST_REVIEWS, contracts.ListReviews(target_type, target_id))
    if output.finish("review list", found):
        return
    for r in found["reviews"]:
        click.echo(f"  [{r['decision']:>7}] {r['target_type']}:{r['target_id'][:8]} "
                  f"by {r.get('reviewer') or '-'}")
