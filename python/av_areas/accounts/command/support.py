"""av support — tickets for paid plans — and av support-bundle, a redacted diagnostics artifact for a support engineer."""
import click

from av_cli import frame, output
from av_cli.core import current_output_mode, ensure_repo, fail, iter_working_files, load_config
from av_core.errors import AVError

from .. import area, contracts
from ..service import support as support_service


def _probes(repo_root) -> list:
    """The same read-only speed snapshot `av doctor --speed` takes."""
    from av_areas.system.service import speedcheck

    return speedcheck.run_real_repo_probes(repo_root, load_config, iter_working_files)


@click.command(name="support-bundle")
@click.argument("output_dir", type=click.Path(file_okay=False), required=False)
@click.option("--migration", "migration_id", help="Also the plan, journal and log of this migration, names replaced.")
def support_bundle(output_dir: str | None, migration_id: str | None) -> None:
    """Collect a redacted diagnostics bundle (versions, health/ready, repo config,
    migration state, container status) for a support engineer. Never includes a raw
    token/password/secret value — see this module's own docstring."""
    try:
        data = frame.run(area.SUPPORT_BUNDLE, contracts.SupportBundle(output_dir, migration_id),
                         command="support-bundle", repo=ensure_repo, probes=_probes)
    except support_service.TokenLeak as leak:
        raise click.ClickException(str(leak)) from None
    if output.finish("support-bundle", data):
        return
    click.secho(f"[OK] Support bundle written to {data['output_dir']}/bundle.json", fg="green")
    click.echo("  Every token/password/secret-shaped config value has been redacted.")


# ---------------------------------------------------------------------------
# av support — tickets for paid plans
# ---------------------------------------------------------------------------

def _done(command: str, data, text: str) -> None:
    if not output.finish(command, data):
        click.echo(text)


@click.group(name="support")
def support() -> None:
    """Support tickets (paid plans)."""


@support.group(name="ticket")
def ticket() -> None:
    """Ask for help and read the answers."""


@ticket.command(name="create")
@click.option("--subject", required=True)
@click.option("--body", required=True, help="What happened.")
@click.option("--attach", "attach_dir", type=click.Path(exists=True, file_okay=False), default=None,
              help="A folder written by `av support-bundle`.")
@click.option("--yes", is_flag=True, help="Send the attachment without asking.")
def ticket_create(subject: str, body: str, attach_dir: str | None, yes: bool) -> None:
    """Open a ticket."""
    command = "support ticket create"
    attached = None
    if attach_dir:
        try:
            attached = support_service.attachment(attach_dir)
        except AVError as refusal:
            fail(None, refusal.code, refusal.message, command=command)
        if not yes:
            if current_output_mode() == "json":
                fail(None, "validation", "Pass --yes to send the attachment.", command=command)
            for name, text in attached.items():
                click.echo(f"--- {name}\n{text[:600]}")
            click.confirm("Send these files to support?", abort=True)
    data = frame.run(area.CREATE_TICKET, contracts.NewTicket(subject, body, attached), command=command)
    _done(command, data,
          f"Ticket {data['id']} opened" + (f"; an answer is due by {data['due_at'][:10]}." if data["due_at"] else "."))


@ticket.command(name="list")
def ticket_list() -> None:
    """This workspace's tickets."""
    data = frame.run(area.LIST_TICKETS, contracts.Nothing(), command="support ticket list")
    _done("support ticket list", data,
          "\n".join(f"{r['id']}  {r['status']:<9} {r['subject']}" for r in data["tickets"]) or "No tickets.")


@ticket.command(name="show")
@click.argument("ticket_id")
def ticket_show(ticket_id: str) -> None:
    """One ticket with its messages."""
    data = frame.run(area.SHOW_TICKET, contracts.OneTicket(ticket_id), command="support ticket show")
    text = [f"{data['subject']} ({data['status']})"]
    text += [f"\n[{m['created_at'][:16]}] {m['author']}:\n{m['body']}" for m in data["messages"]]
    _done("support ticket show", data, "\n".join(text))


@ticket.command(name="reply")
@click.argument("ticket_id")
@click.option("--body", required=True)
def ticket_reply(ticket_id: str, body: str) -> None:
    """Add a message."""
    data = frame.run(area.REPLY_TICKET, contracts.TicketReply(ticket_id, body), command="support ticket reply")
    _done("support ticket reply", data, "Sent.")


@ticket.command(name="close")
@click.argument("ticket_id")
def ticket_close(ticket_id: str) -> None:
    """Close a ticket."""
    data = frame.run(area.CLOSE_TICKET, contracts.OneTicket(ticket_id), command="support ticket close")
    _done("support ticket close", data, "Closed.")


@support.command(name="grant")
@click.argument("hours", type=click.Choice(["1", "24", "72"]))
def support_grant(hours: str) -> None:
    """Let support read this workspace's content for HOURS."""
    data = frame.run(area.GRANT_SUPPORT, contracts.SupportGrant(int(hours)), command="support grant")
    _done("support grant", data, f"Support may read your content until {data['expires_at'][:16]} UTC.")


@support.command(name="revoke")
def support_revoke() -> None:
    """End that permission at once."""
    data = frame.run(area.REVOKE_SUPPORT, contracts.Nothing(), command="support revoke")
    _done("support revoke", data, "Support can no longer read your content.")


@support.command(name="status")
def support_status() -> None:
    """Whether support may read your content right now."""
    data = frame.run(area.SUPPORT_STATUS, contracts.Nothing(), command="support status")
    _done("support status", data, f"Allowed until {data['expires_at'][:16]} UTC." if data["expires_at"]
          else "Not allowed.")
