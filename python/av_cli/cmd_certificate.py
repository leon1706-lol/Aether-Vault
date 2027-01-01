"""av migrate certificate — show, check and share a Migration Integrity Certificate."""
import json as _json
from pathlib import Path

import click

from av_engine.repo import find_repo_root

from .core import current_output_mode, emit_json, ensure_repo, fail


def _load(command: str, what: str) -> dict:
    """A certificate by file path or by the id of a migration of this repository."""
    path = Path(what)
    if not path.is_file():
        if path.suffix == ".json" or len(path.parts) > 1:
            fail(None, "validation", f"there is no file {what}; `av migrate certificate export ID {what}` writes one",
                 command=f"migrate certificate {command}")
        root = find_repo_root()
        path = (root or Path.cwd()) / ".av" / "migrations" / what / "certificate.json"
    try:
        document = _json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        fail(None, "validation", f"no certificate at {what}: {exc}", command=f"migrate certificate {command}")
    if not isinstance(document, dict) or not isinstance(document.get("body"), dict):
        fail(None, "validation", f"{what} is not a certificate", command=f"migrate certificate {command}")
    return document


@click.group()
def certificate():
    """Migration Integrity Certificates: what a migration preserved, signed."""


@certificate.command("show")
@click.argument("what", metavar="ID_OR_FILE")
def certificate_show(what):
    """Show a certificate's result, numbers, exceptions and signer."""
    from av_integrations.migration import certificate as made

    document = _load("show", what)
    if current_output_mode() == "json":
        emit_json(None, "migrate certificate show", data=document)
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
    from av_integrations.migration import certificate as made
    from av_plugin_sdk import certificate as checker

    document = _load("verify", what)
    problems = checker.check(document, key=key)
    held = None
    if in_repo and not problems:
        held = made.missing_in(document["body"], ensure_repo())
    data = {"unchanged": not problems, "problems": problems, "missing": held,
            "result": document["body"].get("result")}
    if with_source and not problems:
        data["source"] = _source_answer(document["body"])
        problems = [*(f"{p['item']}: {p['reason']}" for p in data["source"]["problems"]),
                    *([] if data["source"]["source_unchanged"] else ["the source changed since the migration"])]
    if problems or held:
        fail(None, "integrity_failed", "; ".join(problems or held), command="migrate certificate verify", data=data)
    if current_output_mode() == "json":
        emit_json(None, "migrate certificate verify", data=data)
    else:
        click.echo(f"Unchanged and signed by {document['body']['signer']['fingerprint']}: {data['result']}"
                   + ("; this repository holds everything it lists" if in_repo else ""))


def _source_answer(body: dict) -> dict:
    """Reads the source of the migration this certificate was made for, found by its plan hash."""
    from av_integrations.migration import engine
    from av_integrations.migration.state import MigrationError, State, known
    from av_plugin_sdk.errors import PluginError

    root = ensure_repo()
    found = [name for name in known(root) if State(root, name).plan()["hash"] == body.get("plan_hash")]
    if not found:
        fail(None, "validation", "this repository holds no migration this certificate was made for",
             command="migrate certificate verify")
    try:
        return engine.verify(root, found[0], against_source=True)
    except (MigrationError, PluginError, OSError) as error:
        fail(None, "validation", f"the source cannot be read: {error}", command="migrate certificate verify")


@certificate.command("export")
@click.argument("what", metavar="ID_OR_FILE")
@click.argument("target", type=click.Path(dir_okay=False, path_type=Path))
@click.option("--hide-names", is_flag=True, help="Leave out paths, people and addresses; it still verifies.")
@click.option("--html", "as_page", is_flag=True, help="Write a readable page instead of the certificate.")
@click.option("--overwrite", is_flag=True, help="Replace TARGET when it exists.")
def certificate_export(what, target, hide_names, as_page, overwrite):
    """Write a certificate to TARGET for sharing."""
    from av_integrations.migration import certificate as made

    document = _load("export", what)
    if hide_names:
        document = made.hide_names(document)
    if target.exists() and not overwrite:
        fail(None, "validation", f"{target} exists; use --overwrite", command="migrate certificate export")
    text = made.page(document) if as_page else _json.dumps(document, indent=1, sort_keys=True) + "\n"
    target.write_text(text, encoding="utf-8")
    if current_output_mode() == "json":
        emit_json(None, "migrate certificate export", data={"written": str(target), "names_hidden": hide_names})
    else:
        click.echo(f"Written: {target}")
