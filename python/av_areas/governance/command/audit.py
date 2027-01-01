"""av audit: the query surface of the registry's audit trail (the trail itself is server-side). Reading only;
pruning happens on the server."""
import json

import click

from av_cli import frame, output
from av_cli.core import current_output_mode, emit_json, ensure_repo

from .. import area, contracts


@click.group()
def audit() -> None:
    """Registry audit trail: who did what, when, with what outcome."""


def _common_audit_filters(f):
    """Shared filter-option stack for `list` and `export`, kept as one decorator so the
    two commands can't drift on what they accept."""
    f = click.option("--action", default=None,
                      help="Exact action filter, e.g. commit.push / ref.update / run.create.")(f)
    f = click.option("--action-prefix", default=None,
                      help="Route-family filter, e.g. 'commit.' matches commit.push/commit.pull.")(f)
    f = click.option("--project", "project_id", default=None, help="Scope to one project id.")(f)
    f = click.option("--username", default=None, help="Scope to one resolved actor identity.")(f)
    f = click.option("--status-code", "status_code", default=None, type=int,
                      help="Exact HTTP outcome filter, e.g. 409.")(f)
    f = click.option("--outcome", default=None, type=click.Choice(["ok", "error"]),
                      help="ok = 2xx/3xx, error = 4xx/5xx.")(f)
    f = click.option("--since", default=None, help="ISO-8601 lower bound (inclusive).")(f)
    f = click.option("--until", default=None, help="ISO-8601 upper bound (inclusive).")(f)
    return f


@audit.command("list")
@_common_audit_filters
@click.option("--limit", default=50, show_default=True, type=click.IntRange(1, 500))
@click.option("--offset", default=0, show_default=True,
              help="Legacy offset pagination. Prefer --cursor for repeated/agent polling.")
@click.option("--cursor", default=None,
              help="Opaque page token from a previous response's next_cursor — stable "
                   "under concurrent inserts, unlike --offset. Mutually exclusive with --offset.")
def list_entries(action: str | None, action_prefix: str | None, project_id: str | None,
                 username: str | None, status_code: int | None, outcome: str | None,
                 since: str | None, until: str | None, limit: int, offset: int,
                 cursor: str | None) -> None:
    """List recent audit entries from the configured registry."""
    filters = contracts.AuditFilters(action, action_prefix, project_id, username, status_code, outcome, since, until)
    found = frame.run(area.LIST_AUDIT, contracts.ListAudit(filters, limit, offset, cursor), repo=ensure_repo)
    if output.finish("audit list", found):
        return
    entries = found["entries"]
    if not entries:
        click.secho("No matching audit entries.", fg="yellow")
        return
    for e in entries:
        ts = (e.get("ts") or "")[:19].replace("T", " ")
        who = e.get("username") or "-"
        outcome_str = f" → {e['status_code']}" if e.get("status_code") else ""
        click.echo(f"  [{ts}] {who:<10} {e['action']}{outcome_str}  {e.get('project_id') or '-'}")
        details = e.get("details")
        if isinstance(details, dict) and details:
            rendered = json.dumps(details, sort_keys=True)[:160]
            click.echo(f"      {rendered}")
    total = found["total"]
    if total is not None:
        click.secho(f"  ({offset + len(entries)} of {total}; "
                    "--offset/--cursor for more)", fg="cyan" if total > offset + limit else "")
    if found["next_cursor"]:
        click.echo(f"  next: av audit list --cursor {found['next_cursor']} ...")


@audit.command("export")
@_common_audit_filters
@click.option("--format", "fmt", type=click.Choice(["jsonl", "csv"]), default="jsonl",
              show_default=True)
@click.option("--out", "out_path", default=None, type=click.Path(dir_okay=False),
              help="Write to this file instead of stdout.")
def export_entries(action: str | None, action_prefix: str | None, project_id: str | None,
                   username: str | None, status_code: int | None, outcome: str | None,
                   since: str | None, until: str | None, fmt: str, out_path: str | None) -> None:
    """Export the FILTERED audit trail (no pagination) as jsonl or csv, for compliance."""
    filters = contracts.AuditFilters(action, action_prefix, project_id, username, status_code, outcome, since, until)
    found = frame.run(area.EXPORT_AUDIT, contracts.ExportAudit(filters, fmt, out_path), repo=ensure_repo)
    if out_path:
        if not output.finish("audit export", found):
            click.secho(f"Wrote {found['bytes']} byte(s) to {out_path}", fg="green")
        return
    if output.finish("audit export", found):
        return
    click.echo(found["content"], nl=False)


@audit.command("verify")
@click.option("--since-id", default=0, type=int,
              help="Only re-verify rows after this id (from a previous check's last_id). "
                   "Default 0 verifies the WHOLE chain from the beginning.")
@click.option("--export", "export_path", default=None, type=click.Path(exists=True, dir_okay=False),
              help="Verify OFFLINE against a local jsonl export instead of asking the "
                   "server — genuine independent verification: no server access is used "
                   "at all beyond fetching the public key once (or pass --public-key to "
                   "skip that too).")
@click.option("--public-key", "public_key_hex", default=None,
              help="Hex-encoded ed25519 public key for --export mode. Without it, "
                   "--export fetches the key from the server once (still not trusting "
                   "the server's own verify computation, just its published key).")
@click.option("--expect-last-hash", "expect_last_hash", default=None,
              help="With --export: the head hash you recorded elsewhere. An export whose last row differs "
                   "was truncated or extended, which a valid chain alone cannot reveal.")
@click.option("--anchors", "anchors_path", default=None, type=click.Path(exists=True, dir_okay=False),
              help="Also check every anchor recorded by `av audit anchor` in this file: a row whose hash no longer "
                   "matches was rewritten after it was anchored, and a vanished row was deleted.")
def verify_chain(since_id: int, export_path: str | None, public_key_hex: str | None, expect_last_hash: str | None,
                 anchors_path: str | None) -> None:
    """Verify the audit log's hash chain is intact (v1.3.3, WP-32) — reports the first
    broken row, if any, and whether present signatures verify."""
    if expect_last_hash and not export_path:
        raise click.UsageError("--expect-last-hash only applies together with --export.")
    body = frame.run(area.VERIFY_AUDIT, contracts.VerifyAudit(since_id, export_path, public_key_hex, expect_last_hash,
                                                             anchors_path), repo=ensure_repo)
    if export_path:
        _print_export_check(body, expect_last_hash)
        return
    if current_output_mode() == "json":
        emit_json(None, "audit verify", data=body)
        if anchors_path and body["anchors"]["mismatched"]:
            raise SystemExit(15)
        return
    if anchors_path:
        found = body["anchors"]
        if found["mismatched"]:
            click.secho(f"[FAIL] {len(found['mismatched'])} anchored row(s) were rewritten or deleted: "
                        f"ids {', '.join(str(m['id']) for m in found['mismatched'])}.", fg="red")
            raise SystemExit(15)
        click.echo(f"  Anchors: {found['verified']} verified, {found['pruned']} pruned by retention.")
    if body["ok"]:
        click.secho(f"[OK] Chain intact — {body['checked']} row(s) verified "
                    f"(last_id={body['last_id']}).", fg="green")
    else:
        click.secho(f"[FAIL] Chain broken at audit_log.id={body['broken_at_id']} "
                    f"({body['checked']} row(s) verified before the break).", fg="red")
        raise SystemExit(15)
    _print_signatures(body["signature_checks"])


def _print_signatures(sig: dict) -> None:
    if sig["verified"] or sig["failed"]:
        click.echo(f"  Signatures: {sig['verified']} verified, {sig['failed']} FAILED, "
                   f"{sig['absent']} unsigned.")
        if sig["failed"]:
            raise SystemExit(15)


def _print_export_check(result: dict, expect_last_hash: str | None) -> None:
    if current_output_mode() == "json":
        emit_json(None, "audit verify", data=result)
        if result.get("head_mismatch"):
            raise SystemExit(15)
        return
    if not result["ok"] and result.get("head_mismatch"):
        click.secho(f"[FAIL] The export ends at {result['last_hash']}, not the expected {expect_last_hash}: rows were cut off or added.", fg="red")
        raise SystemExit(15)
    if result["ok"]:
        click.secho(f"[OK] Chain intact (offline, {result['checked']} row(s), "
                    f"no server trust required for the chain itself).", fg="green")
    else:
        click.secho(f"[FAIL] Chain broken at audit_log.id={result['broken_at_id']}.", fg="red")
        raise SystemExit(15)
    _print_signatures(result["signature_checks"])


@audit.command("anchor")
@click.argument("anchors_path", type=click.Path(dir_okay=False))
def anchor_chain(anchors_path: str) -> None:
    """Append the audit chain's current head to ANCHORS_PATH (an append-only file kept OFF the database host).
    Run it on a schedule; `av audit verify --anchors` later proves nothing before an anchor was rewritten."""
    entry = frame.run(area.ANCHOR_AUDIT, contracts.AnchorAudit(anchors_path), repo=ensure_repo)
    if output.finish("audit anchor", entry):
        return
    click.secho(f"[OK] Anchored audit row {entry['id']} in {anchors_path}.", fg="green")


@audit.command("prune")
@click.option("--before-days", default=None, type=int,
              help="Delete entries older than this many days (default: the registry's "
                   "AV_AUDIT_RETENTION_DAYS).")
@click.option("--yes", "-y", is_flag=True, default=False, help="Skip the confirmation prompt.")
@click.option("--dry-run", "dry_run", is_flag=True, default=False,
              help="Report how many entries WOULD be deleted without deleting anything.")
def prune_entries(before_days: int | None, yes: bool, dry_run: bool) -> None:
    """Prune old audit entries on the registry. Admin-only, irreversible (unless --dry-run)."""
    def confirm(server_url: str) -> bool:
        label = f"older than {before_days} day(s)" if before_days is not None else "past the registry's default retention window"
        return click.confirm(f"This permanently deletes audit entries {label} on {server_url}. Continue?", default=False)

    ask = None if yes or current_output_mode() == "json" else confirm
    done = frame.run(area.PRUNE_AUDIT, contracts.PruneAudit(before_days, dry_run), repo=ensure_repo, confirm=ask)
    if done.get("aborted"):
        click.secho("Aborted — nothing pruned.", fg="yellow")
        return
    if output.finish("audit prune", done):
        return
    if dry_run:
        click.secho(f"Would delete {done['would_delete']} audit entry(ies) — nothing was changed.", fg="cyan")
        return
    deleted = done["deleted"]
    click.secho(f"Pruned {deleted} audit entr{'y' if deleted == 1 else 'ies'}.", fg="green")
