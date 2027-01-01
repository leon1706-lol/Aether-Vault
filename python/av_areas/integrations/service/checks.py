"""Checking what a migration or a transfer left behind: files against the source, references, certificates."""
from __future__ import annotations

import json
from pathlib import Path

from av_core.errors import AVError
from av_engine import machine
from av_engine.callsite import repository
from av_engine.repo import find_repo_root
from av_integrations.migration import certificate as made
from av_integrations.migration import engine
from av_integrations.migration.state import MigrationError, State, known
from av_plugin_sdk import certificate as checker
from av_plugin_sdk.errors import PluginError

from .. import contracts

_FAILURES = (MigrationError, PluginError, OSError)


def references(request: contracts.CheckMigration, context) -> dict:
    try:
        result = engine.references(Path(request.root), request.migration_id)
    except _FAILURES as error:
        raise AVError("validation", str(error)) from error
    if result["missing"]:
        first = result["missing"][0]
        raise AVError("integrity_failed", f"{len(result['missing'])} of {result['total']} referenced files cannot be "
                      f"had; the first is {first['path']} ({first['why']})", result)
    return result


def migration(request: contracts.CheckMigration, context) -> dict:
    try:
        result = engine.verify(Path(request.root), request.migration_id, against_source=request.against_source)
    except _FAILURES as error:
        raise AVError("validation", str(error)) from error
    if result["problems"] or result.get("source_unchanged") is False:
        why = (f"{len(result['problems'])} of {result['total']} files differ" if result["problems"]
               else "the source gives another plan today")
        raise AVError("integrity_failed", why, result)
    return result


def load(request: contracts.OneCertificate, context) -> dict:
    """A certificate by file path or by the id of a migration of this repository."""
    what = request.what
    path = Path(what)
    if not path.is_file():
        if path.suffix == ".json" or len(path.parts) > 1:
            raise AVError("validation", f"there is no file {what}; `av migrate certificate export ID {what}` writes one")
        path = (find_repo_root() or Path.cwd()) / ".av" / "migrations" / what / "certificate.json"
    try:
        document = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise AVError("validation", f"no certificate at {what}: {exc}") from exc
    if not isinstance(document, dict) or not isinstance(document.get("body"), dict):
        raise AVError("validation", f"{what} is not a certificate")
    return document


def _source_answer(root: Path, body: dict) -> dict:
    """Reads the source of the migration this certificate was made for, found by its plan hash."""
    found = [name for name in known(root) if State(root, name).plan()["hash"] == body.get("plan_hash")]
    if not found:
        raise AVError("validation", "this repository holds no migration this certificate was made for")
    try:
        return engine.verify(root, found[0], against_source=True)
    except _FAILURES as error:
        raise AVError("validation", f"the source cannot be read: {error}") from error


def certificate(request: contracts.VerifyCertificate, context) -> dict:
    """`integrity_failed` when it was changed, or the repository or the source no longer match it."""
    document = load(contracts.OneCertificate(request.what), context)
    problems = checker.check(document, key=request.key)
    held = None
    if request.in_repo and not problems:
        held = made.missing_in(document["body"], repository(context))
    data = {"unchanged": not problems, "problems": problems, "missing": held,
            "result": document["body"].get("result")}
    if request.against_source and not problems:
        data["source"] = _source_answer(repository(context), document["body"])
        problems = [*(f"{p['item']}: {p['reason']}" for p in data["source"]["problems"]),
                    *([] if data["source"]["source_unchanged"] else ["the source changed since the migration"])]
    if problems or held:
        raise AVError("integrity_failed", "; ".join(problems or held), data)
    return {"data": data, "signer": document["body"]["signer"]["fingerprint"]}


def export_certificate(request: contracts.ExportCertificate, context) -> dict:
    document = load(contracts.OneCertificate(request.what), context)
    if request.hide_names:
        document = made.hide_names(document)
    target = Path(request.target)
    if target.exists() and not request.overwrite:
        raise AVError("validation", f"{target} exists; use --overwrite")
    text = made.page(document) if request.as_page else json.dumps(document, indent=1, sort_keys=True) + "\n"
    target.write_text(text, encoding="utf-8")
    return {"written": str(target), "names_hidden": request.hide_names}


# --- a new machine -------------------------------------------------------------------------------------------------

def _home(home: str | None) -> Path | None:
    return Path(home) if home else None


def export_transfer(request: contracts.ExportTransfer, context) -> dict:
    """`context.extra["log"](line)` hears the progress."""
    code, out = machine.run_capture(["git", "rev-parse", "--show-toplevel"], cwd=Path.cwd())
    if code != 0 or not out.strip():
        raise AVError("validation", "not inside a git repository: run this from the project checkout")
    try:
        return machine.export_transfer(
            Path(out.strip()), Path(request.dest), include_secrets=request.include_secrets, only=request.only,
            allow_dirty=request.allow_dirty, include_claude=request.include_claude,
            registry_backup=request.registry_backup, dry_run=request.dry_run,
            log=context.extra.get("log") or (lambda line: None))
    except machine.TransferError as error:
        raise AVError("validation", str(error)) from error


def import_transfer(request: contracts.ImportTransfer, context) -> dict:
    try:
        return machine.import_transfer(Path(request.source), Path(request.repo), home=_home(request.home),
                                       yes=request.yes, dry_run=request.dry_run)
    except machine.TransferError as error:
        raise AVError("validation", str(error)) from error


def transfer(request: contracts.VerifyTransfer, context) -> dict:
    try:
        result = machine.verify_transfer(Path(request.manifest), Path(request.repo), home=_home(request.home))
    except (OSError, ValueError, KeyError) as error:
        raise AVError("validation", f"cannot verify: {error}") from error
    if not result["ok"]:
        first = (result["missing"] + result["different"])[0]
        raise AVError("validation", f"{len(result['missing'])} missing, {len(result['different'])} different of "
                      f"{result['checked']} files (first: {first})", result)
    return result
