"""av webhooks — management CLI for the registry's signed event subscriptions (v1.2.1).

Talks to the stable /api/webhooks API (same auth as every other client call). Secrets
are write-only from the CLI's perspective: the server stores them for signing and the
list endpoint only ever returns a masked prefix.
"""

import click

from av_cli import frame, output
from av_cli.core import current_output_mode, ensure_repo

from .. import area, contracts


def _run(operation, request, **hooks):
    return frame.run(operation, request, repo=ensure_repo, **hooks)


@click.group()
def webhooks() -> None:
    """Manage signed event-webhook subscriptions on the registry."""


@webhooks.command()
@click.argument("url")
@click.option("--secret", required=True, help="Signing secret (HMAC-SHA256 over body).")
@click.option("--project", "project_id", default=None, help="Scope to one project.")
@click.option("--kind", "kinds", multiple=True, help="Event kind filter (repeatable).")
def add(url: str, secret: str, project_id: str | None, kinds: tuple) -> None:
    """Subscribe URL to registry events, signed with SECRET."""
    body = _run(area.ADD_WEBHOOK, contracts.AddWebhook(url, secret, project_id, kinds))
    if output.finish("webhooks add", body):
        return
    scope = project_id or "all projects"
    click.secho(f"Webhook {body['id'][:8]} added → {url} [{scope}]", fg="green")


@webhooks.command("list")
def list_webhooks() -> None:
    """List webhooks (secrets masked — never printed in full)."""
    found = _run(area.LIST_WEBHOOKS, contracts.Nothing())
    rows = found["webhooks"]
    if output.finish("webhooks list", found):
        return
    if not rows:
        click.secho("No webhooks configured.", fg="yellow")
        return
    for w in rows:
        state = "active" if w.get("active") else "inactive"
        scope = w.get("project_id") or "*"
        health = ""
        if w.get("consecutive_failures"):
            health = f"  ({w['consecutive_failures']} consecutive failure(s))"
        click.echo(f"  [{state}] {w['id'][:8]}  {w['url']}  [{scope}]  secret={w.get('secret')}{health}")
        if w.get("disabled_reason"):
            click.secho(f"      {w['disabled_reason']}", fg="red")


@webhooks.command()
@click.argument("webhook_id")
def remove(webhook_id: str) -> None:
    """Delete a webhook subscription by id."""
    done = _run(area.REMOVE_WEBHOOK, contracts.OneWebhook(webhook_id))
    if output.finish("webhooks remove", done):
        return
    click.secho(f"Webhook {webhook_id[:8]} deleted.", fg="green")


@webhooks.command()
@click.argument("webhook_id")
def test(webhook_id: str) -> None:
    """Deliver a signed ping event to this webhook now."""
    done = _run(area.PING_WEBHOOK, contracts.OneWebhook(webhook_id))
    if output.finish("webhooks test", done):
        return
    click.secho("Signed ping delivered (check your receiver logs).", fg="green")


@webhooks.command()
@click.argument("webhook_id")
def enable(webhook_id: str) -> None:
    """v1.2.5: re-enable a webhook (e.g. after it auto-disabled) and clear its failure streak."""
    done = _run(area.ENABLE_WEBHOOK, contracts.OneWebhook(webhook_id))
    if output.finish("webhooks enable", done):
        return
    click.secho(f"Webhook {webhook_id[:8]} re-enabled.", fg="green")


@webhooks.command()
@click.argument("webhook_id")
def show(webhook_id: str) -> None:
    """v1.2.5: config + health summary + last 5 delivery outcomes for one webhook."""
    found = _run(area.SHOW_WEBHOOK, contracts.OneWebhook(webhook_id))
    row, recent = found["webhook"], found["recent_deliveries"]
    if output.finish("webhooks show", found):
        return

    state = "active" if row.get("active") else "inactive"
    click.echo(f"  {row['id']}  [{state}]  {row['url']}")
    click.echo(f"  project: {row.get('project_id') or '*'}   kinds: {row.get('kinds') or 'all'}")
    click.echo(f"  last success: {row.get('last_success_at') or 'never'}")
    click.echo(f"  last failure: {row.get('last_failure_at') or 'never'}")
    click.echo(f"  consecutive failures: {row.get('consecutive_failures', 0)}")
    if row.get("disabled_reason"):
        click.secho(f"  disabled: {row['disabled_reason']}", fg="red")
    if recent:
        click.echo("  recent deliveries:")
        for d in recent:
            click.echo(f"    [{d['status']:<10}] attempt {d['attempt']}  "
                       f"{d.get('response_code') or d.get('last_error') or ''}  ({d['updated_at']})")


@webhooks.command()
@click.option("--webhook-id", default=None, help="Scope to one webhook.")
@click.option("--status", default=None, type=click.Choice(["pending", "delivered", "failed", "dead"]))
@click.option("--kind", "event_kind", default=None, help="Filter by event kind (e.g. commit).")
@click.option("--since", default=None, help="ISO-8601 lower bound (inclusive).")
@click.option("--until", default=None, help="ISO-8601 upper bound (inclusive).")
@click.option("--limit", default=50, show_default=True, type=click.IntRange(1, 500))
@click.option("--cursor", default=None, help="Page token from a previous response's next_cursor.")
def deliveries(webhook_id: str | None, status: str | None, event_kind: str | None,
               since: str | None, until: str | None, limit: int, cursor: str | None) -> None:
    """v1.2.5: inspect the delivery ledger — attempts, outcomes, dead-letters."""
    body = _run(area.LIST_DELIVERIES, contracts.Deliveries(webhook_id, status, event_kind, since, until, limit, cursor))
    rows = body.get("deliveries", [])
    if output.finish("webhooks deliveries", body):
        return
    if not rows:
        click.secho("No matching deliveries.", fg="yellow")
        return
    for d in rows:
        click.echo(f"  #{d['id']}  [{d['status']:<10}] webhook={d['webhook_id'][:8]}  "
                   f"kind={d.get('event_kind') or '-'}  attempt={d['attempt']}  "
                   f"{d.get('response_code') or d.get('last_error') or ''}")
    if body.get("next_cursor"):
        click.echo(f"  next: av webhooks deliveries --cursor {body['next_cursor']} ...")


@webhooks.command()
@click.option("--status", required=True, type=click.Choice(["failed", "dead"]), help="Which ledger rows to delete.")
@click.option("--webhook-id", default=None, help="Only this webhook's rows.")
@click.option("-y", "--yes", is_flag=True, help="Do not ask first.")
def purge(status: str, webhook_id: str | None, yes: bool) -> None:
    """Delete failed or dead deliveries from the ledger (pending and delivered rows are never touched)."""
    ensure_repo()

    def confirm() -> None:
        if not yes and current_output_mode() != "json":
            click.confirm(f"Delete every {status} delivery" + (f" of webhook {webhook_id}" if webhook_id else "") + "?",
                          abort=True)

    body = _run(area.PURGE_DELIVERIES, contracts.PurgeDeliveries(status, webhook_id), confirm=confirm)
    if output.finish("webhooks purge", body):
        return
    click.secho(f"Deleted {body['deleted']} {status} delivery row(s).", fg="green")


@webhooks.command()
@click.argument("delivery_id", type=int)
def replay(delivery_id: int) -> None:
    """v1.2.5: re-queue one failed/dead delivery for immediate retry."""
    body = _run(area.REPLAY_DELIVERY, contracts.OneDelivery(delivery_id))
    if output.finish("webhooks replay", body):
        return
    click.secho(f"Delivery {delivery_id} re-queued for immediate retry.", fg="green")
