"""av owner price — every price with one command.

Before the cloud sells, the command edits `plans.json` in the source checkout and refreshes the docs. Afterwards (or
with `--server`) it changes the running server's price book, which checkout and the pricing page use at once."""
from __future__ import annotations

import sys
from pathlib import Path

import click

from av_areas.system.service import docs_sync
from av_cli import frame, output
from av_cli.core import current_output_mode, fail
from av_core import pricing

from .. import area, contracts
from ..service import prices
from .owner import owner

_FIELD_OPTIONS = ("base", "per_user", "included_users", "max_users", "storage_gb", "storage_per_user_gb", "overage",
                  "percent", "limit")


def _checkout() -> Path | None:
    try:
        return docs_sync.find_root()
    except docs_sync.NotACheckout:
        return None


def _refresh_docs(root: Path) -> list[str]:
    return docs_sync.sync(root, write=True)["changed"]


def _run(operation, request, command: str):
    return frame.run(operation, request, command=command, checkout=_checkout, refresh_docs=_refresh_docs)


def _money(cents: int | None, currency: str) -> str:
    return "none" if cents is None else f"{currency} {cents / 100:.2f}"


def _describe(result: dict) -> list[str]:
    lines = []
    for change in result["changes"]:
        for field, value in change["new"].items():
            old = change["old"].get(field)
            money = field in ("base", "per_user", "overage_cents_per_gb")
            shown = (_money(old, result["currency"]), _money(value, result["currency"])) if money else (old, value)
            lines.append(f"{change['key']} {field}: {shown[0]} -> {shown[1]}")
    if result.get("affected_customers") is not None:
        lines.append(f"Paying customers affected: {result['affected_customers']}; monthly income "
                     f"{_money(result['monthly_difference_cents'], result['currency'])} different.")
    lines += [f"Warning: {warning}" for warning in result["warnings"]]
    return lines


def _apply(command: str, server: bool, body: dict, yes: bool, dry_run: bool) -> None:
    """Shows the change, asks, then writes it to the source checkout or the server."""
    request = contracts.PriceChange(body, server)
    result = _run(area.PREVIEW_PRICES, request, command)
    if not result["changes"]:
        output.finish(command, {"changes": [], "applied": False}, "Nothing to change.", fg="green")
        return
    if current_output_mode() != "json":
        click.echo("\n".join(_describe(result)))
    if dry_run:
        output.finish(command, {**result, "applied": False}, "Dry run: nothing changed.", fg="green")
        return
    if not yes:
        if current_output_mode() == "json" or not sys.stdin.isatty():
            fail(None, "validation", "Pass --yes to change prices without a question.", command=command)
        click.confirm("Change these prices?", abort=True)
    done = _run(area.APPLY_PRICES, request, command)
    text = (f"Changed {done['file']} and the docs. Commit the change to publish it." if "file" in done
            else f"Changed. Existing customers pay a higher price from {done['effective_at'][:10]}.")
    output.finish(command, {**result, **done, "applied": True}, text, fg="green")


def _common(function):
    function = click.option("--server", is_flag=True, help="Change the signed-in server's price book.")(function)
    function = click.option("--dry-run", is_flag=True, help="Only show what would change.")(function)
    return click.option("--yes", is_flag=True, help="Do not ask.")(function)


@owner.group(name="price")
def price() -> None:
    """Show and change every price."""


@price.command(name="list")
@click.option("--server", is_flag=True)
def price_list(server: bool) -> None:
    """The prices in force."""
    data = _run(area.LIST_PRICES, contracts.PriceList(server), "owner price list")
    if output.finish("owner price list", data):
        return
    money = data["currency"]
    for name, plan in data["plans"].items():
        click.echo(f"{name:<16} {_money(plan['base'], money):>12}  + {_money(plan['per_user'], money)} per user"
                   f"  storage {plan['storage_gb']} GB + {plan['storage_per_user_gb']} GB/user")
    for name, entry in data["discounts"].items():
        click.echo(f"discount:{name:<8} {entry.get('percent', '-')}%" if "percent" in entry else f"discount:{name}")
    for name, entry in data["services"].items():
        click.echo(f"service:{name:<9} {_money(entry['base'], money)}")


@price.command(name="set")
@click.argument("target")
@click.option("--base", help="Monthly price in euros (services: one-time).")
@click.option("--per-user", help="Price per extra user in euros.")
@click.option("--included-users")
@click.option("--max-users", help="A number or 'none'.")
@click.option("--storage-gb")
@click.option("--storage-per-user-gb")
@click.option("--overage", help="Euros per extra GB and month.")
@click.option("--percent", help="Discounts only.")
@click.option("--limit", help="Discounts only: how many customers.")
@_common
def price_set(target: str, yes: bool, dry_run: bool, server: bool, **fields) -> None:
    """Set values of a plan, `discount:NAME` or `service:NAME`."""
    values = {name: fields[name] for name in _FIELD_OPTIONS if fields.get(name) is not None}
    if not values:
        fail(None, "validation", "Give at least one value, such as --base=9.", command="owner price set")
    _apply("owner price set", server, {"set": target, "values": values}, yes, dry_run)


@price.command(name="adjust")
@click.option("--all", "every", is_flag=True, help="Every plan that costs something.")
@click.option("--plan", "plan_name", help="One plan.")
@click.option("--by", required=True, help="+10% or -2 (euros); write --by=-2.")
@click.option("--exact", is_flag=True, help="Do not round.")
@_common
def price_adjust(every: bool, plan_name: str | None, by: str, exact: bool, yes: bool, dry_run: bool, server: bool) -> None:
    """Raise or lower prices together."""
    if every == bool(plan_name):
        fail(None, "validation", "Give either --all or --plan NAME.", command="owner price adjust")
    plans = list(pricing.shipped_catalog()["order"]) if every else [plan_name]
    _apply("owner price adjust", server, {"adjust": plans, "by": by, "exact": exact}, yes, dry_run)


@price.command(name="history")
@click.option("--server", is_flag=True)
def price_history(server: bool) -> None:
    """Earlier changes."""
    data = _run(area.PRICE_HISTORY, contracts.PriceList(server), "owner price history")
    if output.finish("owner price history", data):
        return
    for entry in data["changes"]:
        click.echo(f"{entry.get('created_at', '')[:10]} {entry['key']} {entry['old']} -> {entry['new']}"
                   + ("  (undone)" if entry.get("undone") else ""))
    if not data["changes"]:
        click.echo("No price was changed yet.")


@price.command(name="undo")
@click.option("--server", is_flag=True)
def price_undo(server: bool) -> None:
    """Take back the newest change."""
    data = _run(area.UNDO_PRICE, contracts.PriceList(server), "owner price undo")
    output.finish("owner price undo", data, "Taken back.", fg="green")


__all__ = ["price", "prices"]
