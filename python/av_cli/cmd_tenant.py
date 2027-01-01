"""av tenant — DB-backed tenant administration (v1.3.2), remote over HTTP. `create` is
gated behind an operator's own `admin` scope rather than a separate platform-superadmin
tier. `list`/`show SLUG`/`update`/`suspend`/`resume` (V1.9.0) sit behind the same scope.
"""

from .core import *  # noqa: F401,F403 -- shared prelude (stdlib + helpers)
from .core import current_output_mode, emit_json, fail, resolve_remote


def _client(repo_root):
    from av_engine.client import VaultClient

    return VaultClient(*resolve_remote(repo_root))


@click.group()
def tenant() -> None:
    """Manage the tenant boundary on the configured registry (remote-administrable)."""


@tenant.command(name="create")
@click.argument("slug")
@click.argument("name")
def tenant_create(slug: str, name: str) -> None:
    """Provision a new tenant (requires an admin-scoped credential)."""
    repo_root = ensure_repo()
    client = _client(repo_root)
    try:
        resp = client.session.post(f"{client.server_url}/api/tenants",
                                    json={"slug": slug, "name": name})
    except Exception:
        fail(None, "unreachable_queued", "Registry unreachable — no tenant was created.")
    if resp.status_code == 403:
        fail(None, "scope_denied", "Your token lacks the admin scope.", command="tenant create")
    if resp.status_code != 200:
        fail(None, "validation", f"Tenant creation failed: HTTP {resp.status_code} {resp.text[:200]}",
             command="tenant create")
    result = resp.json()
    if current_output_mode() == "json":
        emit_json(None, "tenant create", data=result)
        return
    verb = "Created" if result["status"] == "created" else "Already exists"
    click.secho(f"{verb}: {slug} ({result['id']})", fg="green")


@tenant.command(name="show")
@click.argument("tenant_ref", required=False)
def tenant_show(tenant_ref: str | None) -> None:
    """Show your own tenant, or TENANT_REF (slug or id; needs the admin scope)."""
    from .admin_http import call

    repo_root = ensure_repo()
    path = f"/api/tenants/{tenant_ref}" if tenant_ref else "/api/tenants/me"
    result = call(repo_root, "tenant show", "GET", path, missing=f"No such tenant '{tenant_ref}'.")
    if current_output_mode() == "json":
        emit_json(None, "tenant show", data=result)
        return
    click.echo(f"  {result['id']}  {result['slug']}  {result['name']}  [{result['status']}]")


@tenant.command(name="list")
@click.option("--status", type=click.Choice(["active", "suspended"]), default=None)
def tenant_list(status: str | None) -> None:
    """List every tenant on the registry (admin scope)."""
    from .admin_http import call

    result = call(ensure_repo(), "tenant list", "GET", "/api/tenants", params={"status": status} if status else None)
    if current_output_mode() == "json":
        emit_json(None, "tenant list", data=result)
        return
    for t in result["tenants"]:
        click.echo(f"  {t['id']}  {t['slug']:<20} {t['name']}  [{t['status']}]")


@tenant.command(name="update")
@click.argument("tenant_ref")
@click.option("--name", default=None, help="New display name.")
@click.option("--settings", "settings_json", default=None, metavar="JSON", help="Replacement settings object.")
def tenant_update(tenant_ref: str, name: str | None, settings_json: str | None) -> None:
    """Rename a tenant and/or replace its settings."""
    from .admin_http import call

    body: dict = {}
    if name is not None:
        body["name"] = name
    if settings_json is not None:
        try:
            body["settings"] = json.loads(settings_json)
        except ValueError:
            fail(None, "validation", "--settings must be a JSON object.", command="tenant update")
    if not body:
        fail(None, "validation", "Give --name and/or --settings.", command="tenant update")
    result = call(ensure_repo(), "tenant update", "PATCH", f"/api/tenants/{tenant_ref}", json_body=body,
                  missing=f"No such tenant '{tenant_ref}'.")
    if current_output_mode() == "json":
        emit_json(None, "tenant update", data=result)
        return
    click.secho(f"Updated {result['slug']}.", fg="green")


@tenant.command(name="suspend")
@click.argument("tenant_ref")
def tenant_suspend(tenant_ref: str) -> None:
    """Suspend a tenant: every one of its credentials answers tenant_denied (22) until resumed."""
    from .admin_http import call

    result = call(ensure_repo(), "tenant suspend", "POST", f"/api/tenants/{tenant_ref}/suspend",
                  missing=f"No such tenant '{tenant_ref}'.")
    if current_output_mode() == "json":
        emit_json(None, "tenant suspend", data=result)
        return
    click.secho(f"Tenant '{result['slug']}' suspended.", fg="green")


@tenant.command(name="resume")
@click.argument("tenant_ref")
def tenant_resume(tenant_ref: str) -> None:
    """Lift a tenant suspension."""
    from .admin_http import call

    result = call(ensure_repo(), "tenant resume", "POST", f"/api/tenants/{tenant_ref}/resume",
                  missing=f"No such tenant '{tenant_ref}'.")
    if current_output_mode() == "json":
        emit_json(None, "tenant resume", data=result)
        return
    click.secho(f"Tenant '{result['slug']}' active.", fg="green")


@tenant.group(name="entitlements")
def tenant_entitlements() -> None:
    """A tenant's plan: which paid features it may use and how many active users it may have."""


@tenant_entitlements.command(name="show")
@click.argument("tenant_ref")
def entitlements_show(tenant_ref: str) -> None:
    """Show TENANT_REF's entitlements (none = unrestricted)."""
    from .admin_http import call

    result = call(ensure_repo(), "tenant entitlements show", "GET", f"/api/tenants/{tenant_ref}/entitlements",
                  missing=f"No such tenant '{tenant_ref}'.")
    if current_output_mode() == "json":
        emit_json(None, "tenant entitlements show", data=result)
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
    from .admin_http import call

    if clear == bool(plan or seats is not None or features):
        fail(None, "validation", "Give --clear, or --plan/--seats/--feature (not both).", command="tenant entitlements set")
    body: dict = {"plan": None} if clear else {k: v for k, v in
                                               (("plan", plan), ("seats", seats), ("features", list(features) or None))
                                               if v is not None}
    result = call(ensure_repo(), "tenant entitlements set", "PUT", f"/api/tenants/{tenant_ref}/entitlements",
                  json_body=body, missing=f"No such tenant '{tenant_ref}'.")
    if current_output_mode() == "json":
        emit_json(None, "tenant entitlements set", data=result)
        return
    click.secho(f"Updated entitlements of {result['slug']}.", fg="green")
