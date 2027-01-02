"""av billing — the workspace's subscription. Payment itself happens on the provider's page in the browser."""
import click

from av_cli import frame, output
from av_cli.core import EditionGroup, current_output_mode, fail

from .. import area, contracts

_PLANS = ("pro", "team", "enterprise")


def _money(cents: int, currency: str) -> str:
    return f"{cents // 100}.{cents % 100:02d} {currency}"


def _open(url: str, no_browser: bool) -> None:
    if no_browser or current_output_mode() == "json":
        return
    import webbrowser

    try:
        webbrowser.open(url)
    except Exception:
        pass


account_option = click.option("--account", "account_name", default=None, help="The account (default: the active one).")


@click.group(name="billing", cls=EditionGroup)
def billing() -> None:
    """Subscription, users and storage limit."""


@billing.command(name="status")
@account_option
def status(account_name: str) -> None:
    """Plan, users, storage and the monthly price."""
    data = frame.run(area.BILLING_STATUS, contracts.ForAccount(account_name), command="billing status")
    if output.finish("billing status", data):
        return
    click.echo(f"Plan: {data['plan'] or 'unrestricted (self-hosted)'}" + (f" ({data['access']})" if data["access"] else ""))
    sub = data["subscription"]
    if sub:
        click.echo(f"  {sub['users']} user(s), {_money(sub['monthly_cents'], sub['currency'])} a month plus VAT via {sub['provider']}")
        if sub["ends_at"]:
            click.echo(f"  ends {sub['ends_at'][:10]}")
        if sub["pending"]:
            click.echo(f"  at renewal: {sub['pending']['plan']} with {sub['pending']['users']} user(s)")
    limit = data["storage_limit_bytes"]
    click.echo(f"  storage: {data['stored_bytes'] / 1e9:.2f} GB" + (f" of {limit / 1e9:.0f} GB" if limit is not None else ""))


@billing.command(name="upgrade")
@click.argument("plan", type=click.Choice(_PLANS))
@click.option("--users", type=int, default=None, help="How many users to pay for.")
@click.option("--country", default=None, metavar="XX", help="Two-letter country code (needed to buy).")
@click.option("--company", default=None, help="Buying for a company: its name.")
@click.option("--vat-id", default=None, help="The company's VAT id.")
@click.option("--private", "private", is_flag=True, help="Buying as a private person.")
@click.option("--accept-withdrawal", is_flag=True, help="Private: start at once and accept the withdrawal notice.")
@click.option("--referral", "code", default=None, help="A friend's referral code (first purchase only).")
@click.option("--no-browser", is_flag=True, help="Print the payment page instead of opening it.")
@account_option
def upgrade(plan, users, country, company, vat_id, private, accept_withdrawal, code, no_browser, account_name) -> None:
    """Buy PLAN, or move an existing subscription to it."""
    data = frame.run(area.UPGRADE_PLAN, contracts.Upgrade(
        plan=plan, account=account_name, users=users, country=country, company=company, vat_id=vat_id,
        private=private, accept_withdrawal=accept_withdrawal, referral=code), command="billing upgrade")
    if "url" not in data:
        output.finish("billing upgrade", data, f"Plan {data['plan']} with {data['users']} user(s), "
              + ("from the next renewal." if data["when"] == "period_end" else "starting now."), fg="green")
        return
    price = (f"{_money(data['gross_cents'], data['currency'])} a month including VAT" if data["gross_cents"] is not None
             else f"{_money(data['net_cents'], data['currency'])} a month plus VAT")
    _open(data["url"], no_browser)
    output.finish("billing upgrade", data, f"{price}. Pay here:\n  {data['url']}\nThe plan changes once the payment is confirmed.", fg="green")


@billing.command(name="users")
@click.argument("count", type=int)
@click.option("--max-users", type=int, default=None, help="Enterprise: how far automatic provisioning may add users.")
@click.option("--yes", is_flag=True, help="Accept the additional monthly cost.")
@account_option
def users(count, max_users, yes, account_name) -> None:
    """Pay for COUNT users."""
    data = frame.run(area.SET_SEATS, contracts.SetSeats(count, account_name, max_users, yes), command="billing users")
    output.finish("billing users", data, f"{data['users']} user(s), "
          + ("from the next renewal." if data["when"] == "period_end" else "effective now."), fg="green")


@billing.command(name="portal")
@click.option("--no-browser", is_flag=True)
@account_option
def portal(no_browser, account_name) -> None:
    """Invoices and payment method at the provider."""
    data = frame.run(area.BILLING_PORTAL, contracts.ForAccount(account_name), command="billing portal")
    _open(data["url"], no_browser)
    output.finish("billing portal", data, data["url"], fg="green")


@billing.command(name="cancel")
@click.option("--yes", is_flag=True, help="Do not ask.")
@account_option
def cancel(yes, account_name) -> None:
    """End the subscription with the paid month."""
    if not yes:
        if current_output_mode() == "json":
            fail(None, "validation", "Pass --yes to cancel.", command="billing cancel")
        click.confirm("Cancel the subscription at the end of the paid month?", abort=True)
    data = frame.run(area.CANCEL_PLAN, contracts.ForAccount(account_name), command="billing cancel")
    output.finish("billing cancel", data, "Cancelled; it runs until " + (data["ends_at"] or "the end of the paid month")[:10] + ".", fg="green")


@billing.command(name="storage-limit")
@click.argument("amount")
@account_option
def storage_limit(amount, account_name) -> None:
    """Agree to pay for extra storage up to AMOUNT euros a month, or `off`."""
    data = frame.run(area.SET_STORAGE_LIMIT, contracts.StorageLimit(amount, account_name),
                     command="billing storage-limit")
    set_to = data["storage_cap_cents"]
    output.finish("billing storage-limit", data, "Extra storage is off." if set_to is None
          else f"Extra storage up to {_money(set_to, 'EUR')} a month.", fg="green")


@billing.command(name="referral")
@account_option
def referral(account_name) -> None:
    """Your code: a friend's first paid month earns you both one free month."""
    data = frame.run(area.REFERRAL, contracts.ForAccount(account_name), command="billing referral")
    output.finish("billing referral", data, f"Your code: {data['code']}  ({data['paid']} paid, {data['waiting']} free "
          f"month(s) waiting, at most {data['per_year']} a year)\nThey buy with: av billing upgrade PLAN --referral "
          f"{data['code']}", fg="green")


@billing.command(name="program")
@click.argument("name", type=click.Choice(["academic", "startup"]))
@click.option("--note", default="", help="What we should know: university, company, team size.")
@account_option
def program(name, note, account_name) -> None:
    """Apply for the academic (50% off Team) or startup (50% off Enterprise) discount."""
    data = frame.run(area.APPLY_PROGRAM, contracts.Program(name, note, account_name), command="billing program")
    output.finish("billing program", data, f"Granted: {data['percent']}% off." if data["granted"]
          else f"Sent for review; see `av support ticket show {data['ticket']}`.", fg="green")


@billing.command(name="service")
@click.argument("name", type=click.Choice(["migration", "onboarding", "workshop"]))
@click.option("--note", default="", help="What you need and when.")
@account_option
def paid_service(name, note, account_name) -> None:
    """Ask for a migration, onboarding or workshop; it is invoiced separately."""
    data = frame.run(area.ASK_SERVICE, contracts.Program(name, note, account_name), command="billing service")
    price = "included in your plan" if data["net_cents"] == 0 else _money(data["net_cents"], "EUR") + " plus VAT"
    output.finish("billing service", data, f"Request sent ({price}); see `av support ticket show {data['ticket']}`.", fg="green")
