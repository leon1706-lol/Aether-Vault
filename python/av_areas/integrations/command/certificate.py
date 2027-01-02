"""av migrate certificate — show, check and share a Migration Integrity Certificate."""
from pathlib import Path

import click

from av_cli import frame, output
from av_cli.core import ensure_repo

from .. import area, contracts


def _run(operation, request, action: str, **hooks):
    return frame.run(operation, request, command=f"migrate certificate {action}", repo=ensure_repo, **hooks)


@click.group()
def certificate():
    """Migration Integrity Certificates: what a migration preserved, signed."""


@certificate.command("show")
@click.argument("what", metavar="ID_OR_FILE")
def certificate_show(what):
    """Show a certificate's result, numbers, exceptions and signer."""
    from av_integrations.migration import certificate as made

    document = _run(area.READ_CERTIFICATE, contracts.OneCertificate(what), "show")
    if output.finish("migrate certificate show", document):
        return
    body = document["body"]
    click.echo(f"{body.get('result')}  signed by {body.get('signer', {}).get('name')} "
               f"({body.get('signer', {}).get('fingerprint')})")
    for name in ("transfer", "verification", "meaning"):
        answer = body.get(name, {})
        click.echo(f"{name:<13} {answer.get('done')} of {answer.get('total')}")
    for point in [*body.get("exceptions", []), *body.get("open", [])]:
        click.echo(f"  - {made.shown(document, point.get('item', ''))} {point.get('reason', '')}".rstrip())


@certificate.command("verify")
@click.argument("what", metavar="ID_OR_FILE")
@click.option("--key", help="Fingerprint the signer must have.")
@click.option("--repo", "in_repo", is_flag=True, help="Also check that this repository still holds what it lists.")
@click.option("--against-source", "with_source", is_flag=True,
              help="Also read the source again and say whether it still matches (needs the migration in this repository).")
def certificate_verify(what, key, in_repo, with_source):
    """Check that a certificate is unchanged and signed (exit code 26 when not)."""
    checked = _run(area.VERIFY_CERTIFICATE, contracts.VerifyCertificate(what, key, in_repo, with_source), "verify")
    data = checked["data"]
    if not output.finish("migrate certificate verify", data):
        click.echo(f"Unchanged and signed by {checked['signer']}: {data['result']}"
                   + ("; this repository holds everything it lists" if in_repo else ""))


@certificate.command("export")
@click.argument("what", metavar="ID_OR_FILE")
@click.argument("target", type=click.Path(dir_okay=False, path_type=Path))
@click.option("--hide-names", is_flag=True, help="Leave out paths, people and addresses; it still verifies.")
@click.option("--html", "as_page", is_flag=True, help="Write a readable page instead of the certificate.")
@click.option("--overwrite", is_flag=True, help="Replace TARGET when it exists.")
def certificate_export(what, target, hide_names, as_page, overwrite):
    """Write a certificate to TARGET for sharing."""
    request = contracts.ExportCertificate(what, str(target), hide_names, as_page, overwrite)
    written = _run(area.EXPORT_CERTIFICATE, request, "export")
    if not output.finish("migrate certificate export", written):
        click.echo(f"Written: {target}")
