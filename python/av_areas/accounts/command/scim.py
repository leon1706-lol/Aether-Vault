"""av scim — SCIM provisioning-token administration. SCIM itself is driven by the identity provider, not by this
command line; what this does is mint the `scim`-scoped token the provider authenticates with, using the same
database-backed tokens as `av token`.
"""
import click

from av_cli import frame, output
from av_cli.core import ensure_repo

from .. import area, contracts


def _run(operation, request, command: str, **hooks):
    return frame.run(operation, request, command=command, repo=ensure_repo, **hooks)


@click.group()
def scim() -> None:
    """Manage SCIM 2.0 provisioning access on the configured registry."""


@scim.command(name="status")
def scim_status() -> None:
    """Confirm the SCIM endpoint is mounted and reachable (needs `pysaml2`-free — SCIM
    has no optional dependency — but still absent if `python/av_server/scim.py` failed
    to import for some other reason)."""
    result = _run(area.SCIM_STATUS, contracts.Nothing(), "scim status")
    if output.finish("scim status", result):
        return
    if result["mounted"]:
        click.secho("SCIM (/scim/v2) is mounted on this registry.", fg="green")
    else:
        click.secho(f"SCIM does not appear to be mounted (HTTP {result['status_code']}).", fg="yellow")


@scim.group(name="token")
def scim_token() -> None:
    """Create/revoke tokens carrying the `scim` scope, for your IdP's provisioning connector."""


@scim_token.command(name="create")
@click.argument("name")
@click.option("--expires-in-days", "expires_in_days", type=int, default=None,
              help="Optional: this token stops authenticating after N days.")
def scim_token_create(name: str, expires_in_days: int | None) -> None:
    """Mint a `scim`-scoped token — paste it into your IdP's SCIM connector as its
    Bearer credential. Printed exactly once, same rule as every other token in this
    system."""
    endpoint: dict = {}
    result = _run(area.CREATE_SCIM_TOKEN, contracts.CreateToken(name, expires_in_days=expires_in_days),
                  "scim token create", endpoint=lambda url: endpoint.update(url=url))
    if output.finish("scim token create", result):
        return
    click.secho(f"SCIM token created: {result['token']}", fg="green")
    click.secho("Save this — it won't be shown again. Configure it as your IdP's SCIM "
                "Bearer token, pointed at "
                f"{endpoint['url']}", fg="yellow")
    click.secho("This token can create, update, and deprovision every user and group in "
                "your tenant — treat it with the same care as an admin credential, not a "
                "read-only one.", fg="yellow")


@scim_token.command(name="revoke")
@click.argument("token_id")
def scim_token_revoke(token_id: str) -> None:
    """Revoke a SCIM token by id (see `av token list` — SCIM tokens show `scim` in their
    scopes). Takes effect immediately for new requests."""
    data = _run(area.REVOKE_SCIM_TOKEN, contracts.OneId(token_id), "scim token revoke")
    if output.finish("scim token revoke", data):
        return
    click.secho(f"SCIM token '{token_id}' revoked.", fg="green")
