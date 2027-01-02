"""av token — DB-backed, remote-administrable API tokens. The alternative to `av auth add-user` (which needs shell
access to the compose `.env` file): a token minted here works from any machine that can reach the registry, gated by
the `token:write` scope. `av auth *` stays the path for a single server, beside it.
"""
import click

from av_cli import frame, output
from av_cli.core import ensure_repo

from .. import area, contracts


@click.group()
def token() -> None:
    """Manage DB-backed API tokens on the configured registry (remote-administrable)."""


@token.command(name="create")
@click.argument("name")
@click.option("--scope", "scopes", multiple=True,
              help="Restrict this token to specific permissions (repeatable), e.g. "
                   "--scope improver:write --scope review. Omit for a token that "
                   "carries exactly its creator's role-derived permissions.")
@click.option("--expires-in-days", "expires_in_days", type=click.IntRange(min=1), default=None,
              help="This token stops authenticating after N days "
                   "(default: the registry's AV_TOKEN_DEFAULT_TTL_DAYS, 90 unless changed).")
@click.option("--no-expiry", "no_expiry", is_flag=True, default=False,
              help="Mint a token that never expires (an explicit opt-out of the default lifetime).")
def token_create(name: str, scopes: tuple[str, ...], expires_in_days: int | None, no_expiry: bool) -> None:
    """Mint a new API token, scoped to your own tenant. Prints the token exactly once —
    it is never retrievable again (only its hash is stored server-side)."""
    result = frame.run(area.CREATE_TOKEN, contracts.CreateToken(name, scopes, expires_in_days, no_expiry),
                       command="token create", repo=ensure_repo)
    if output.finish("token create", result):
        return
    click.secho(f"Token created: {result['token']}", fg="green")
    click.secho("Save this — it won't be shown again.", fg="yellow")
    if result.get("expires_at"):
        click.secho(f"Expires: {result['expires_at']}", fg="cyan")


@token.command(name="list")
def token_list() -> None:
    """List tokens for your own tenant (masked — the hash is never returned)."""
    data = frame.run(area.LIST_TOKENS, contracts.Nothing(), command="token list", repo=ensure_repo)
    if output.finish("token list", data):
        return
    if not data["tokens"]:
        click.secho("No tokens on this registry for your tenant.", fg="yellow")
        return
    for t in data["tokens"]:
        status = "revoked" if t.get("revoked_at") else "active"
        scope_suffix = f"  [scopes: {', '.join(t['scopes'])}]" if t.get("scopes") else ""
        expiry_suffix = f"  (expires {t['expires_at']})" if t.get("expires_at") else ""
        click.echo(f"  {t['id']}  {t['name']}  {t['prefix']}...  [{status}]{scope_suffix}{expiry_suffix}")


@token.command(name="revoke")
@click.argument("token_id")
def token_revoke(token_id: str) -> None:
    """Revoke a token by id (see `av token list`). Takes effect immediately for any
    new authentication attempt; an already-cached resolution on the server can lag by
    up to AV_AUTH_CACHE_TTL_SECS (default 30s)."""
    data = frame.run(area.REVOKE_TOKEN, contracts.OneId(token_id), command="token revoke", repo=ensure_repo)
    if output.finish("token revoke", data):
        return
    click.secho(f"Token '{token_id}' revoked.", fg="green")
