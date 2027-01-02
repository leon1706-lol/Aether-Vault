"""av role — DB-backed RBAC: list built-in and custom roles and grant or revoke bindings, remote over HTTP like
`av token` and `av user`.

Roles use the same scope vocabulary as `av auth add-user --scope` (`services/auth.py::require_scope`'s scope
strings) — a role binding is just a different, DB-backed way to arrive at the same list of scopes.
"""
import click

from av_cli import frame, output
from av_cli.core import ensure_repo

from .. import area, contracts


def _run(operation, request, command: str):
    return frame.run(operation, request, command=command, repo=ensure_repo)


@click.group()
def role() -> None:
    """List roles and manage grants (remote-administrable)."""


@role.command(name="list")
def role_list() -> None:
    """List every role visible to your tenant — the six built-ins plus any custom ones."""
    data = _run(area.LIST_ROLES, contracts.Nothing(), "role list")
    if output.finish("role list", data):
        return
    for r in data["roles"]:
        kind = "builtin" if r["builtin"] else "custom"
        click.echo(f"  {r['name']:<12} [{kind}]  {', '.join(r['permissions'])}")


@role.command(name="grant")
@click.argument("subject_type", type=click.Choice(["user", "group", "token"]))
@click.argument("subject_id")
@click.argument("role_id")
@click.option("--project", "project_id", default=None,
              help="Scope this grant to one project instead of the whole tenant.")
def role_grant(subject_type: str, subject_id: str, role_id: str, project_id: str | None) -> None:
    """Grant ROLE_ID (see `av role list`) to SUBJECT_ID."""
    result = _run(area.GRANT_ROLE, contracts.RoleGrant(subject_type, subject_id, role_id, project_id), "role grant")
    if output.finish("role grant", result):
        return
    click.secho(f"Granted '{role_id}' to {subject_type} '{subject_id}'.", fg="green")


@role.command(name="bindings")
@click.option("--subject", "subject_id", default=None, help="Filter to one subject id.")
def role_bindings(subject_id: str | None) -> None:
    """List active role bindings on your tenant."""
    data = _run(area.LIST_BINDINGS, contracts.Bindings(subject_id), "role bindings")
    if output.finish("role bindings", data):
        return
    for b in data["bindings"]:
        scope_suffix = f" (project {b['scope_id']})" if b["scope_type"] == "project" else ""
        click.echo(f"  {b['id']}  {b['subject_type']}:{b['subject_id']} -> {b['role_id']}{scope_suffix}")


@role.command(name="revoke")
@click.argument("binding_id")
def role_revoke(binding_id: str) -> None:
    """Revoke a role binding by id (see `av role bindings`)."""
    data = _run(area.REVOKE_BINDING, contracts.OneId(binding_id), "role revoke")
    if output.finish("role revoke", data):
        return
    click.secho(f"Binding '{binding_id}' revoked.", fg="green")


@role.command(name="show")
@click.argument("role_ref")
def role_show(role_ref: str) -> None:
    """Show one role (name or id) with its scopes."""
    result = _run(area.SHOW_ROLE, contracts.OneId(role_ref), "role show")
    if output.finish("role show", result):
        return
    kind = "builtin" if result["builtin"] else "custom"
    click.echo(f"  {result['name']} [{kind}]: {', '.join(result['permissions'])}")


@role.command(name="create")
@click.argument("name")
@click.option("--scope", "scopes", multiple=True, required=True, help="A scope the role carries (repeatable).")
@click.option("--description", default=None)
def role_create(name: str, scopes: tuple, description: str | None) -> None:
    """Create a custom role from existing scopes (never more than your own token holds)."""
    result = _run(area.CREATE_ROLE, contracts.CreateRole(name, scopes, description), "role create")
    if output.finish("role create", result):
        return
    click.secho(f"Role '{name}' {result['status']} ({result['id']}).", fg="green")
