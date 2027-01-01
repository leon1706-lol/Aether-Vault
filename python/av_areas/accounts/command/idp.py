"""av idp — SSO identity provider administration, remote over HTTP.

A thin surface over the `/api/sso-providers*` routes — provider secrets (`client_secret`) are encrypted on the server
before storage and never come back in plaintext (`av idp show` and `list` always see the masked form).
"""
import json as _json

import click

from av_cli import frame, output
from av_cli.core import ensure_repo

from .. import area, contracts


def _run(operation, request, command: str):
    return frame.run(operation, request, command=command, repo=ensure_repo)


@click.group()
def idp() -> None:
    """Manage SSO identity providers (OIDC/SAML) on the configured registry."""


@idp.command(name="add")
@click.argument("name")
@click.option("--kind", type=click.Choice(["oidc", "saml"]), required=True)
@click.option("--issuer", default=None, help="OIDC: the IdP's issuer URL.")
@click.option("--client-id", default=None, help="OIDC: the client id registered with the IdP.")
@click.option("--client-secret", default=None, help="OIDC: the client secret (encrypted at rest).")
@click.option("--idp-metadata-url", default=None, help="SAML: URL to the IdP's metadata document.")
@click.option("--idp-metadata-file", type=click.Path(exists=True), default=None,
              help="SAML: path to a local IdP metadata XML file (read and inlined).")
@click.option("--jit/--no-jit", "jit_provisioning", default=False,
              help="Just-in-time provision unknown users on first login (default: off, "
                   "meaning only already-linked/pre-provisioned identities can log in).")
@click.option("--claims-email", default="email", help="Claim/attribute name carrying the user's email.")
@click.option("--claims-name", default="name", help="Claim/attribute name carrying the display name.")
@click.option("--claims-groups", default="groups", help="Claim/attribute name carrying group membership.")
@click.option("--group-role", "group_roles", multiple=True,
              help="Map an IdP group to a role, repeatable: --group-role 'Engineering=maintainer'.")
@click.option("--config-json", default=None,
              help="Raw JSON merged over everything above (escape hatch for fields this "
                   "command doesn't have a flag for yet).")
@click.option("--disabled", is_flag=True, help="Create the provider but leave it disabled.")
def idp_add(name, kind, issuer, client_id, client_secret, idp_metadata_url, idp_metadata_file,
            jit_provisioning, claims_email, claims_name, claims_groups, group_roles,
            config_json, disabled) -> None:
    """Register a new SSO provider. Prints its id — pass that to `av login --provider`."""
    result = _run(area.ADD_PROVIDER, contracts.AddProvider(
        name=name, kind=kind, issuer=issuer, client_id=client_id, client_secret=client_secret,
        metadata_url=idp_metadata_url, metadata_file=idp_metadata_file, jit_provisioning=jit_provisioning,
        claims_email=claims_email, claims_name=claims_name, claims_groups=claims_groups, group_roles=group_roles,
        config_json=config_json, disabled=disabled), "idp add")
    if output.finish("idp add", result):
        return
    click.secho(f"Created SSO provider '{name}' ({result['id']}, kind={kind}).", fg="green")


@idp.command(name="list")
def idp_list() -> None:
    """List SSO providers configured for your tenant (secrets always masked)."""
    data = _run(area.LIST_PROVIDERS, contracts.Nothing(), "idp list")
    if output.finish("idp list", data):
        return
    if not data["providers"]:
        click.secho("No SSO providers configured for your tenant.", fg="yellow")
        return
    for p in data["providers"]:
        status = "enabled" if p["enabled"] else "disabled"
        click.echo(f"  {p['id']}  {p['name']}  [{p['kind']}, {status}]")


@idp.command(name="show")
@click.argument("provider_id")
def idp_show(provider_id: str) -> None:
    """Show one SSO provider's config (secrets masked)."""
    result = _run(area.SHOW_PROVIDER, contracts.OneId(provider_id), "idp show")
    if output.finish("idp show", result):
        return
    click.echo(_json.dumps(result, indent=2, sort_keys=True))


@idp.command(name="test")
@click.argument("provider_id")
def idp_test(provider_id: str) -> None:
    """Check that a provider's IdP metadata/config is reachable (not a full login)."""
    result = _run(area.TEST_PROVIDER, contracts.OneId(provider_id), "idp test")
    if output.finish("idp test", result):
        return
    if result.get("ok"):
        click.secho(f"OK — provider '{provider_id}' is reachable.", fg="green")
    else:
        click.secho(f"FAILED — {result.get('error') or result.get('note', 'unreachable')}", fg="red")


@idp.command(name="remove")
@click.argument("provider_id")
def idp_remove(provider_id: str) -> None:
    """Delete an SSO provider. Existing `user_identities` links are left in place
    (harmless once the provider itself is gone -- login for it simply 404s)."""
    data = _run(area.REMOVE_PROVIDER, contracts.OneId(provider_id), "idp remove")
    if output.finish("idp remove", data):
        return
    click.secho(f"Removed SSO provider '{provider_id}'.", fg="green")
