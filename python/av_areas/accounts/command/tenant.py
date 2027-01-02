"""av tenant — DB-backed tenant administration, remote over HTTP. `create` needs an operator's own `admin` scope
rather than a separate platform tier. `list`/`show SLUG`/`update`/`suspend`/`resume` sit behind the same scope.
"""
import click

from av_cli import frame, output
from av_cli.core import ensure_repo

from .. import area, contracts


def _run(operation, request, command: str):
    return frame.run(operation, request, command=command, repo=ensure_repo)


@click.group()
def tenant() -> None:
    """Manage the tenant boundary on the configured registry (remote-administrable)."""


@tenant.command(name="create")
@click.argument("slug")
@click.argument("name")
def tenant_create(slug: str, name: str) -> None:
    """Provision a new tenant (requires an admin-scoped credential)."""
    result = _run(area.CREATE_TENANT, contracts.CreateTenant(slug, name), "tenant create")
    if output.finish("tenant create", result):
        return
    verb = "Created" if result["status"] == "created" else "Already exists"
    click.secho(f"{verb}: {slug} ({result['id']})", fg="green")


@tenant.command(name="show")
@click.argument("tenant_ref", required=False)
def tenant_show(tenant_ref: str | None) -> None:
    """Show your own tenant, or TENANT_REF (slug or id; needs the admin scope)."""
    result = _run(area.SHOW_TENANT, contracts.OneTenant(tenant_ref), "tenant show")
    if output.finish("tenant show", result):
        return
    click.echo(f"  {result['id']}  {result['slug']}  {result['name']}  [{result['status']}]")


@tenant.command(name="list")
@click.option("--status", type=click.Choice(["active", "suspended"]), default=None)
def tenant_list(status: str | None) -> None:
    """List every tenant on the registry (admin scope)."""
    result = _run(area.LIST_TENANTS, contracts.ListTenants(status), "tenant list")
    if output.finish("tenant list", result):
        return
    for t in result["tenants"]:
        click.echo(f"  {t['id']}  {t['slug']:<20} {t['name']}  [{t['status']}]")


@tenant.command(name="update")
@click.argument("tenant_ref")
@click.option("--name", default=None, help="New display name.")
@click.option("--settings", "settings_json", default=None, metavar="JSON", help="Replacement settings object.")
def tenant_update(tenant_ref: str, name: str | None, settings_json: str | None) -> None:
    """Rename a tenant and/or replace its settings."""
    result = _run(area.UPDATE_TENANT, contracts.UpdateTenant(tenant_ref, name, settings_json), "tenant update")
    if output.finish("tenant update", result):
        return
    click.secho(f"Updated {result['slug']}.", fg="green")


@tenant.command(name="suspend")
@click.argument("tenant_ref")
def tenant_suspend(tenant_ref: str) -> None:
    """Suspend a tenant: every one of its credentials answers tenant_denied (22) until resumed."""
    result = _run(area.SUSPEND_TENANT, contracts.OneTenant(tenant_ref), "tenant suspend")
    if output.finish("tenant suspend", result):
        return
    click.secho(f"Tenant '{result['slug']}' suspended.", fg="green")


@tenant.command(name="resume")
@click.argument("tenant_ref")
def tenant_resume(tenant_ref: str) -> None:
    """Lift a tenant suspension."""
    result = _run(area.RESUME_TENANT, contracts.OneTenant(tenant_ref), "tenant resume")
    if output.finish("tenant resume", result):
        return
    click.secho(f"Tenant '{result['slug']}' active.", fg="green")


@tenant.group(name="entitlements")
def tenant_entitlements() -> None:
    """A tenant's plan: which paid features it may use and how many active users it may have."""


@tenant_entitlements.command(name="show")
@click.argument("tenant_ref")
def entitlements_show(tenant_ref: str) -> None:
    """Show TENANT_REF's entitlements (none = unrestricted)."""
    result = _run(area.SHOW_ENTITLEMENTS, contracts.OneTenant(tenant_ref), "tenant entitlements show")
    if output.finish("tenant entitlements show", result):
        return
    record = result["entitlements"]
    if record is None:
        click.echo(f"{result['slug']}: unrestricted (no entitlements set)")
        return
    seats = record["seats"] or "unlimited"
    click.echo(f"{result['slug']}: plan={record['plan']} seats={seats} features={', '.join(record['features']) or 'none'}")


@tenant_entitlements.command(name="set")
@click.argument("tenant_ref")
@click.option("--plan", default=None, help="community | team | enterprise | custom (defaults come from the plan).")
@click.option("--seats", default=None, type=click.IntRange(min=0), help="Active users allowed; 0 = unlimited.")
@click.option("--feature", "features", multiple=True, help="Enabled feature (repeatable; sso, scim, audit_export, rsi, or *).")
@click.option("--clear", is_flag=True, help="Remove the record: the tenant becomes unrestricted again.")
def entitlements_set(tenant_ref: str, plan: str | None, seats: int | None, features: tuple, clear: bool) -> None:
    """Set TENANT_REF's plan, seat limit and enabled features."""
    result = _run(area.SET_ENTITLEMENTS, contracts.SetEntitlements(tenant_ref, plan, seats, features, clear),
                  "tenant entitlements set")
    if output.finish("tenant entitlements set", result):
        return
    click.secho(f"Updated entitlements of {result['slug']}.", fg="green")
