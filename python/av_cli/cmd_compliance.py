"""av compliance — a signed evidence pack for auditors."""
from __future__ import annotations

from .core import *  # noqa: F401,F403 -- shared prelude (stdlib + helpers)
from .core import current_output_mode, emit_json, fail, resolve_remote


@click.group()
def compliance() -> None:
    """Evidence for auditors (Enterprise). Evidence, not a certification."""


def _checked(command: str, data: bytes, public_key: str | None) -> dict:
    from .compliance_verify import verify_pack

    result = verify_pack(data, public_key)
    if not result["ok"]:
        fail(None, "validation", f"Verification failed: {result['reason']}.", command=command)
    return result


@compliance.command(name="export")
@click.option("-o", "--out", "out_path", type=click.Path(dir_okay=False), default="av-evidence.zip", show_default=True)
def compliance_export(out_path: str) -> None:
    """Download the signed pack: audit trail, lineage, approvals, access list and a summary."""
    from av_engine.client import VaultClient

    client = VaultClient(*resolve_remote(ensure_repo()))
    try:
        resp = client.session.post(f"{client.server_url}/api/compliance/export", timeout=600)
    except Exception as exc:
        fail(None, getattr(exc, "av_code", None) or "unreachable_queued",
             str(exc) if getattr(exc, "av_code", None) else "Registry unreachable.", command="compliance export")
    if resp.status_code >= 400:
        code = "scope_denied" if resp.status_code == 403 else "validation"
        fail(None, code, f"Export failed: HTTP {resp.status_code} {resp.text[:200]}", command="compliance export")
    result = _checked("compliance export", resp.content, None)
    Path(out_path).write_bytes(resp.content)
    if current_output_mode() == "json":
        emit_json(None, "compliance export", data={**result, "file": out_path})
    else:
        click.echo(f"Wrote {out_path} ({result['audit_entries']} audit entries, checked).")


@compliance.command(name="verify")
@click.argument("pack", type=click.Path(exists=True, dir_okay=False))
@click.option("--public-key", help="The key you expect, from the registry's /api/admin/audit/public-key.")
def compliance_verify(pack: str, public_key: str | None) -> None:
    """Check a pack without any server."""
    result = _checked("compliance verify", Path(pack).read_bytes(), public_key)
    if current_output_mode() == "json":
        emit_json(None, "compliance verify", data=result)
    else:
        click.echo(f"Intact: {result['audit_entries']} audit entries, made {result['generated_at'][:16]}.")
        if not result["key_checked"]:
            click.echo(f"Signed with {result['public_key']} - compare it with the registry's key (--public-key).")
