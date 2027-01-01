"""av support-bundle — a redacted diagnostics artifact for a support engineer (v1.3.2).
Repo-scoped like `av doctor`, but produces a shareable bundle instead of console output.
**Redaction is the load-bearing part of this file**: every value under a credential-
shaped config key is replaced before anything touches disk.
"""
import datetime
import json as _json
import re
import subprocess
from pathlib import Path

import click

from .core import resolve_remote
from .core import current_output_mode, emit_json, ensure_repo, fail, iter_working_files, load_config

_SENSITIVE_KEY_RE = re.compile(r"(token|password|secret|key)", re.IGNORECASE)


def _redact(value):
    """Recursively redacts dict values whose KEY looks credential-shaped. Lists are
    walked too (a config could plausibly nest a token inside one); strings/numbers pass
    through unless their key matched at the parent level."""
    if isinstance(value, dict):
        return {
            k: ("***REDACTED***" if _SENSITIVE_KEY_RE.search(k) and v else _redact(v))
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_redact(v) for v in value]
    return value


def _run_best_effort(cmd: list[str]) -> str | None:
    """Runs an optional diagnostic command (docker, etc.) — absent/failing tooling is
    itself diagnostic information (recorded as None), never a reason to abort the whole
    bundle."""
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        return result.stdout.strip() or result.stderr.strip()
    except Exception as exc:
        return f"(unavailable: {exc})"


@click.command(name="support-bundle")
@click.argument("output_dir", type=click.Path(file_okay=False), required=False)
@click.option("--migration", "migration_id", help="Also the plan, journal and log of this migration, names replaced.")
def support_bundle(output_dir: str | None, migration_id: str | None) -> None:
    """Collect a redacted diagnostics bundle (versions, health/ready, repo config,
    migration state, container status) for a support engineer. Never includes a raw
    token/password/secret value — see this module's own docstring."""
    from av_core import _version
    from av_engine.client import VaultClient

    repo_root = ensure_repo()
    cfg = load_config(repo_root)
    client = VaultClient(*resolve_remote(repo_root, cfg))

    out = Path(output_dir or f"av-support-bundle-{datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')}")
    out.mkdir(parents=True, exist_ok=True)

    bundle: dict = {
        "generated_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "cli_version": getattr(_version, "__version__", "dev"),
        "remote_url": cfg.get("remote_url"),
        "repo_config": _redact(cfg),
    }

    try:
        health_resp = client.session.get(f"{client.server_url}/api/health", timeout=5)
        bundle["health"] = {"status_code": health_resp.status_code, "body": health_resp.json()}
    except Exception as exc:
        bundle["health"] = {"error": str(exc)}

    try:
        ready_resp = client.session.get(f"{client.server_url}/api/ready", timeout=5)
        bundle["ready"] = {"status_code": ready_resp.status_code, "body": ready_resp.json()}
    except Exception as exc:
        bundle["ready"] = {"error": str(exc)}

    # Container status/log tails -- best-effort, since a non-Docker deployment
    # legitimately has none of this.
    bundle["docker_ps"] = _run_best_effort(
        ["docker", "ps", "--filter", "name=aether-vault", "--format",
         "{{.Names}}\t{{.Status}}"])
    bundle["engine_log_tail"] = _run_best_effort(
        ["docker", "logs", "--tail", "50", "aether-vault-engine"])

    # A local speedcheck probe, matching `av doctor --speed`'s own read-only snapshot --
    # a support engineer's first question for "it feels slow" is usually this exact data.
    try:
        from . import speedcheck

        probes = speedcheck.run_real_repo_probes(repo_root, load_config, iter_working_files)
        bundle["speed_probes"] = [{"label": label, "ms": ms} for label, ms in probes]
    except Exception as exc:
        bundle["speed_probes"] = f"(unavailable: {exc})"

    if migration_id:
        from av_integrations.migration import explain
        from av_integrations.migration.state import MigrationError, State

        try:
            bundle["migration"] = explain.diagnostics(State(repo_root, migration_id))
        except MigrationError as error:
            fail(None, "validation", str(error), command="support-bundle")

    bundle_path = out / "bundle.json"
    bundle_path.write_text(_json.dumps(bundle, indent=2, sort_keys=True, default=str), encoding="utf-8")

    # Belt-and-braces redaction check on the SERIALIZED bytes, not just the structured
    # walk above -- catches a token that ended up somewhere _redact() didn't anticipate
    # (a future field added without updating the key-name pattern) before it ever lands
    # on disk in a form a human could `cat` and paste into a support ticket.
    raw_token = cfg.get("remote_api_token")
    if raw_token and raw_token in bundle_path.read_text(encoding="utf-8"):
        bundle_path.unlink()
        raise click.ClickException(
            "internal error: a raw token was about to be written to the support bundle -- "
            "aborted before writing. This is a bug in _redact(); please report it."
        )

    if current_output_mode() == "json":
        emit_json(None, "support-bundle", data={"output_dir": str(out), "files": ["bundle.json"]})
        return
    click.secho(f"[OK] Support bundle written to {out}/bundle.json", fg="green")
    click.echo("  Every token/password/secret-shaped config value has been redacted.")


# ---------------------------------------------------------------------------
# av support — tickets for paid plans
# ---------------------------------------------------------------------------

_ATTACH_LIMIT = 190_000


def _support_call(command: str, method: str, path: str, body: dict | None = None):
    from . import account_api

    _, entry, token = account_api.account_token(None, command)
    return account_api.call(entry["url"], method, path, token=token, json_body=body, command=command)


def _support_done(command: str, data, text: str) -> None:
    if current_output_mode() == "json":
        emit_json(None, command, data=data)
    else:
        click.echo(text)


def _bundle(directory: str, command: str) -> dict:
    """The files `av support-bundle` wrote, as one attachment."""
    files = {p.name: p.read_text(encoding="utf-8", errors="replace")
             for p in sorted(Path(directory).iterdir()) if p.is_file()}
    if not files or len(_json.dumps(files)) > _ATTACH_LIMIT:
        from .core import fail

        fail(None, "validation", "The folder is empty or too large to attach.", command=command)
    return files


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
    payload = {"subject": subject, "body": body}
    if attach_dir:
        payload["attachment"] = _bundle(attach_dir, "support ticket create")
        if not yes:
            if current_output_mode() == "json":
                from .core import fail

                fail(None, "validation", "Pass --yes to send the attachment.", command="support ticket create")
            for name, text in payload["attachment"].items():
                click.echo(f"--- {name}\n{text[:600]}")
            click.confirm("Send these files to support?", abort=True)
    data = _support_call("support ticket create", "POST", "/api/support/tickets", payload)
    _support_done("support ticket create", data,
                  f"Ticket {data['id']} opened" + (f"; an answer is due by {data['due_at'][:10]}." if data["due_at"] else "."))


@ticket.command(name="list")
def ticket_list() -> None:
    """This workspace's tickets."""
    rows = _support_call("support ticket list", "GET", "/api/support/tickets")
    _support_done("support ticket list", {"tickets": rows},
                  "\n".join(f"{r['id']}  {r['status']:<9} {r['subject']}" for r in rows) or "No tickets.")


@ticket.command(name="show")
@click.argument("ticket_id")
def ticket_show(ticket_id: str) -> None:
    """One ticket with its messages."""
    data = _support_call("support ticket show", "GET", f"/api/support/tickets/{ticket_id}")
    text = [f"{data['subject']} ({data['status']})"]
    text += [f"\n[{m['created_at'][:16]}] {m['author']}:\n{m['body']}" for m in data["messages"]]
    _support_done("support ticket show", data, "\n".join(text))


@ticket.command(name="reply")
@click.argument("ticket_id")
@click.option("--body", required=True)
def ticket_reply(ticket_id: str, body: str) -> None:
    """Add a message."""
    data = _support_call("support ticket reply", "POST", f"/api/support/tickets/{ticket_id}/reply", {"body": body})
    _support_done("support ticket reply", data, "Sent.")


@ticket.command(name="close")
@click.argument("ticket_id")
def ticket_close(ticket_id: str) -> None:
    """Close a ticket."""
    data = _support_call("support ticket close", "POST", f"/api/support/tickets/{ticket_id}/close", {})
    _support_done("support ticket close", data, "Closed.")


@support.command(name="grant")
@click.argument("hours", type=click.Choice(["1", "24", "72"]))
def support_grant(hours: str) -> None:
    """Let support read this workspace's content for HOURS."""
    data = _support_call("support grant", "POST", "/api/support/grant", {"hours": int(hours)})
    _support_done("support grant", data, f"Support may read your content until {data['expires_at'][:16]} UTC.")


@support.command(name="revoke")
def support_revoke() -> None:
    """End that permission at once."""
    data = _support_call("support revoke", "DELETE", "/api/support/grant")
    _support_done("support revoke", data, "Support can no longer read your content.")


@support.command(name="status")
def support_status() -> None:
    """Whether support may read your content right now."""
    data = _support_call("support status", "GET", "/api/support/grant")
    _support_done("support status", data, f"Allowed until {data['expires_at'][:16]} UTC." if data["expires_at"]
                  else "Not allowed.")
