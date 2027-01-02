"""av compliance: a signed evidence pack for auditors."""
import click

from av_cli import frame, output
from av_cli.core import ensure_repo

from .. import area, contracts


@click.group()
def compliance() -> None:
    """Evidence for auditors (Enterprise). Evidence, not a certification."""


@compliance.command(name="export")
@click.option("-o", "--out", "out_path", type=click.Path(dir_okay=False), default="av-evidence.zip", show_default=True)
def compliance_export(out_path: str) -> None:
    """Download the signed pack: audit trail, lineage, approvals, access list and a summary."""
    result = frame.run(area.EXPORT_PACK, contracts.ExportPack(out_path), repo=ensure_repo)
    if not output.finish("compliance export", result):
        click.echo(f"Wrote {out_path} ({result['audit_entries']} audit entries, checked).")


@compliance.command(name="verify")
@click.argument("pack", type=click.Path(exists=True, dir_okay=False))
@click.option("--public-key", help="The key you expect, from the registry's /api/admin/audit/public-key.")
def compliance_verify(pack: str, public_key: str | None) -> None:
    """Check a pack without any server."""
    result = frame.run(area.VERIFY_PACK, contracts.VerifyPack(pack, public_key))
    if not output.finish("compliance verify", result):
        click.echo(f"Intact: {result['audit_entries']} audit entries, made {result['generated_at'][:16]}.")
        if not result["key_checked"]:
            click.echo(f"Signed with {result['public_key']} - compare it with the registry's key (--public-key).")
