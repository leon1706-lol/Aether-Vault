"""av alerts: rules that send a mail or a chat message."""
import json
import os

import click

from av_cli import frame, output
from av_cli.core import current_output_mode, ensure_repo, fail

from .. import area, contracts

_KINDS = ("failed_run", "metric_change", "budget", "storage", "weekly_report", "migration_approval",
          "migration_finished", "migration_failed", "sync_conflict")


def _run(operation, request, command: str):
    return frame.run(operation, request, repo=ensure_repo, command=command)


@click.group()
def alerts() -> None:
    """Alerts by email, Slack or Teams."""


@alerts.command(name="add")
@click.argument("kind", type=click.Choice(_KINDS))
@click.option("--channel", type=click.Choice(["email", "slack", "teams"]), required=True)
@click.option("--target", help="Email address, or AV_ALERT_URL / a prompt for a webhook address.")
@click.option("--metric", help="metric_change: which metric.")
@click.option("--percent", type=float, help="metric_change: smallest change; storage: how full.")
@click.option("--direction", type=click.Choice(["up", "down", "any"]), help="metric_change only.")
@click.option("--all-projects", is_flag=True, help="Not only this project.")
def alerts_add(kind, channel, target, metric, percent, direction, all_projects) -> None:
    """Add a rule. A Slack or Teams address is a secret: better pass it in AV_ALERT_URL than on the command line."""
    target = target or os.environ.get("AV_ALERT_URL")
    if not target:
        if current_output_mode() == "json":
            fail(None, "validation", "Give --target or set AV_ALERT_URL.", command="alerts add")
        target = click.prompt("Address", hide_input=channel != "email")
    request = contracts.AddAlert(kind, channel, target, metric, percent, direction, all_projects)
    data = _run(area.ADD_ALERT, request, "alerts add")
    output.finish("alerts add", data, f"Alert {data['id']} added.")


@alerts.command(name="list")
def alerts_list() -> None:
    """Every rule of this workspace."""
    data = _run(area.LIST_ALERTS, contracts.Nothing(), "alerts list")
    output.finish("alerts list", data, "\n".join(
        f"{r['id']}  {r['kind']:<14} {r['target']}  {json.dumps(r['config']) if r['config'] else ''}".rstrip()
        for r in data["alerts"]) or "No alerts.")


@alerts.command(name="remove")
@click.argument("alert_id")
def alerts_remove(alert_id: str) -> None:
    """Delete a rule."""
    data = _run(area.REMOVE_ALERT, contracts.OneAlert(alert_id), "alerts remove")
    output.finish("alerts remove", data, "Removed.")


@alerts.command(name="test")
@click.argument("alert_id")
def alerts_test(alert_id: str) -> None:
    """Send a test message through a rule."""
    data = _run(area.TEST_ALERT, contracts.OneAlert(alert_id), "alerts test")
    output.finish("alerts test", data, "Queued; it arrives within a minute.")
