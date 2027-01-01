"""av owner price — every price with one command.

Before the cloud sells, the command edits `plans.json` in the source checkout and refreshes the docs. Afterwards (or
with `--server`) it changes the running server's price book, which checkout and the pricing page use at once."""
from __future__ import annotations

import json as _json
import re
import sys
from pathlib import Path

from .core import *  # noqa: F401,F403 -- shared prelude (stdlib + helpers)
from .core import current_output_mode, emit_json, fail
from av_engine import fsutil
from . import account_api, docs_sync
from .cmd_owner import _done, owner
from av_server import price_rules, pricing

CATALOG = Path("python") / "av_server" / "plans.json"
_FIELD_OPTIONS = ("base", "per_user", "included_users", "max_users", "storage_gb", "storage_per_user_gb", "overage",
                  "percent", "limit")


def _checkout() -> Path | None:
    try:
        root = docs_sync.find_root()
    except docs_sync.NotACheckout:
        return None
    return root if (root / CATALOG).exists() else None


def _cloud_is_live(root: Path) -> bool:
    try:
        return bool(_json.loads((root / "website" / "site.config.json").read_text(encoding="utf-8"))["cloud_live"])
    except (OSError, ValueError, KeyError):
        return False


def _source(server: bool) -> Path | None:
    """The checkout whose plans.json the command edits, or None for the server's price book."""
    if server:
        return None
    root = _checkout()
    return root if root is not None and not _cloud_is_live(root) else None


def _server(command: str, method: str, path: str, body: dict | None = None):
    _, entry, token = account_api.account_token(None, command)
    return account_api.call(entry["url"], method, path, token=token, json_body=body, command=command)


def _block(text: str, name: str, start: int) -> tuple[int, int]:
    """The span of the object that follows `"name":` after `start`."""
    opening = text.index("{", text.index(f'"{name}":', start))
    depth = 0
    for position in range(opening, len(text)):
        depth += {"{": 1, "}": -1}.get(text[position], 0)
        if depth == 0:
            return opening, position + 1
    raise price_rules.PriceError(f"plans.json: '{name}' is not closed")


def edit_catalog_text(text: str, changes: list[dict]) -> str:
    """plans.json with the new numbers, everything else left as it is."""
    for change in changes:
        kind, name = price_rules.split_target(change["key"])
        section, _ = _block(text, price_rules.SECTIONS[kind][0], 0)
        start, end = _block(text, name, section)
        entry = text[start:end]
        for field, value in change["new"].items():
            entry, count = re.subn(rf'("{field}"\s*:\s*)(-?\d+|null)', lambda m, v=value: m[1] + _json.dumps(v), entry, count=1)
            if count != 1:
                raise price_rules.PriceError(f"plans.json: no '{field}' in '{name}'")
        text = text[:start] + entry + text[end:]
    return text


def _history_path() -> Path:
    return fsutil.USER_CONFIG_DIR / "owner" / "price_history.json"


def _history() -> list[dict]:
    try:
        return _json.loads(_history_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def _write_source(root: Path, changes: list[dict]) -> list[str]:
    path = root / CATALOG
    path.write_bytes(edit_catalog_text(path.read_text(encoding="utf-8"), changes).encode("utf-8"))
    return docs_sync.sync(root, write=True)["changed"]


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


def _apply(command: str, server: bool, request: dict, local, yes: bool, dry_run: bool) -> None:
    """Shows the change, asks, then writes it to the source checkout or the server."""
    root = _source(server)
    if root is None:
        result = _server(command, "POST", "/api/platform/prices/preview", request)
    else:
        catalog = pricing.shipped_catalog(root / CATALOG)
        try:
            changes = local(catalog)
        except price_rules.PriceError as exc:
            fail(None, "validation", str(exc), command=command)
        result = {"changes": changes, "currency": catalog["currency"],
                  "warnings": price_rules.below_cost(price_rules.apply_to(catalog, changes))}
    if not result["changes"]:
        _done(command, {"changes": [], "applied": False}, "Nothing to change.")
        return
    if current_output_mode() != "json":
        click.echo("\n".join(_describe(result)))
    if dry_run:
        _done(command, {**result, "applied": False}, "Dry run: nothing changed.")
        return
    if not yes:
        if current_output_mode() == "json" or not sys.stdin.isatty():
            fail(None, "validation", "Pass --yes to change prices without a question.", command=command)
        click.confirm("Change these prices?", abort=True)
    if root is None:
        done = _server(command, "POST", "/api/platform/prices", request)
        _done(command, {**result, **done, "applied": True},
              f"Changed. Existing customers pay a higher price from {done['effective_at'][:10]}.")
        return
    refreshed = _write_source(root, result["changes"])
    fsutil.atomic_write_json(_history_path(), _history() + [result["changes"]])
    _done(command, {**result, "applied": True, "file": CATALOG.as_posix(), "docs_refreshed": len(refreshed)},
          f"Changed {CATALOG.as_posix()} and the docs. Commit the change to publish it.")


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
    root = _source(server)
    catalog = _server("owner price list", "GET", "/api/platform/prices") if root is None \
        else pricing.shipped_catalog(root / CATALOG)
    data = {key: catalog[key] for key in ("currency", "plans", "discounts", "services")}
    if root is None:
        data["not_accepted"] = catalog["not_accepted"]
    if current_output_mode() == "json":
        emit_json(None, "owner price list", data=data)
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
    _apply("owner price set", server, {"set": target, "values": values},
           lambda catalog: price_rules.set_values(catalog, target, values), yes, dry_run)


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
    _apply("owner price adjust", server, {"adjust": plans, "by": by, "exact": exact},
           lambda catalog: price_rules.adjust(catalog, plans, by, exact), yes, dry_run)


@price.command(name="history")
@click.option("--server", is_flag=True)
def price_history(server: bool) -> None:
    """Earlier changes."""
    if _source(server) is None:
        entries = _server("owner price history", "GET", "/api/platform/prices/history")
    else:
        entries = [change for batch in reversed(_history()) for change in batch]
    if current_output_mode() == "json":
        emit_json(None, "owner price history", data={"changes": entries})
        return
    for entry in entries:
        click.echo(f"{entry.get('created_at', '')[:10]} {entry['key']} {entry['old']} -> {entry['new']}"
                   + ("  (undone)" if entry.get("undone") else ""))
    if not entries:
        click.echo("No price was changed yet.")


@price.command(name="undo")
@click.option("--server", is_flag=True)
def price_undo(server: bool) -> None:
    """Take back the newest change."""
    command = "owner price undo"
    root = _source(server)
    if root is None:
        changes = _server(command, "POST", "/api/platform/prices/undo", {})["changes"]
    else:
        history = _history()
        if not history:
            fail(None, "validation", "No price change to take back.", command=command)
        changes = [{"key": c["key"], "old": c["new"], "new": c["old"]} for c in history[-1]]
        _write_source(root, changes)
        fsutil.atomic_write_json(_history_path(), history[:-1])
    _done(command, {"changes": changes}, "Taken back.")
