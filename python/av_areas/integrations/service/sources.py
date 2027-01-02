"""What could move, before anything is moved, and writing a repository out again for another tool."""
from __future__ import annotations

from pathlib import Path

from av_core.errors import AVError
from av_integrations import adapters
from av_integrations.migration import engine, export, export_remote, scan
from av_integrations.migration import plan as plans
from av_plugin_sdk.context import Connection
from av_plugin_sdk.errors import PluginError

from .. import contracts
from .refusals import guarded


def listing(request: contracts.Nothing, context) -> dict:
    rows = [{"name": name, "levels": sorted({f.source for f in getattr(cls, "MAPPING", ())}),
             "about": (cls.__doc__ or "").split("\n")[0].strip()} for name, cls in sorted(adapters.SOURCES.items())]
    rows += [{"name": name, "levels": [], "about": "installed plugin"}
             for name in guarded(adapters.installed_sources)]
    return {"sources": rows}


def discover(request: contracts.DiscoverFolder, context) -> dict:
    base = Path(request.path).resolve()
    rows = []
    for folder in [base, *sorted(p for p in base.iterdir() if p.is_dir() and not p.name.startswith("."))]:
        for name in adapters.SOURCES:
            if name == "folder":
                continue
            found = guarded(lambda n=name, f=folder: adapters.create(n).detect(str(f)))
            if found:
                rows.append({"path": str(folder), "source": name, "confidence": found.confidence,
                             "details": dict(found.details)})
    return {"found": rows}


def computer(request: contracts.ScanComputer, context) -> dict:
    return {"found": guarded(lambda: scan.scan([Path(f).resolve() for f in request.folders], usual=not request.only))}


def inspect(request: contracts.InspectSource, context):
    """The source's own description (`seen`) and its JSON form (`data`)."""
    def look():
        used, where = request.name, request.location
        if not used:
            used, detected = adapters.detect(request.location)
            where = detected.location
        source = engine.open_source(used, where, request.connection)
        try:
            return source.inspect(where, plans.scope(plans.options()))
        finally:
            source.close()

    seen = guarded(look)
    return {"seen": seen, "data": seen.to_json()}


def write_out(request: contracts.WriteOut, context) -> dict:
    """`context.extra["note"](names)` hears what cannot be carried over, before anything is written."""
    repo_root, kind, dest = Path(request.root), request.kind, request.dest
    try:
        if kind in export.LOCAL:
            planned = export.check(kind, repo_root, Path(dest), overwrite=request.overwrite)
        else:
            planned = export_remote.plan(kind, repo_root, dest, ref=request.ref)
        if context.extra.get("note"):
            context.extra["note"](planned["not_carried"])
        if request.connection and kind not in ("huggingface", "oci"):
            raise export.MigrationError(f"a {kind} export signs in with that tool's own settings, not with --connection")
        signed = (engine.signed_in(request.connection, dest, kind)
                  if request.connection and not request.dry_run else None)
        if request.allow_private and kind == "oci":
            signed = signed or Connection("", kind)
            signed = Connection(signed.name, kind, signed.url, signed.secret, {**signed.options, "allow_private": "true"})
        return planned if request.dry_run else _write(request, repo_root, signed)
    except (export.MigrationError, PluginError, ValueError, OSError) as exc:
        raise AVError("validation", str(exc)) from exc


def _write(request: contracts.WriteOut, repo_root: Path, signed) -> dict:
    kind, dest, ref, overwrite = request.kind, request.dest, request.ref, request.overwrite
    if kind in ("git", "dvc"):
        return export.to_git(repo_root, Path(dest), overwrite=overwrite, dvc=kind == "dvc")
    if kind == "filesystem":
        return export.to_filesystem(repo_root, Path(dest), ref=ref, overwrite=overwrite)
    if kind == "huggingface":
        return export_remote.to_huggingface(repo_root, dest, ref=ref, overwrite=overwrite,
                                            token=signed.secret or None if signed else None)
    if kind == "mlflow":
        return export_remote.to_mlflow(repo_root, dest, request.experiment or repo_root.name, ref=ref,
                                       overwrite=overwrite)
    if kind == "oci":
        return export_remote.to_oci(repo_root, dest, ref=ref, overwrite=overwrite, connection=signed)
    return export_remote.to_storage(kind, repo_root, dest, ref=ref, overwrite=overwrite,
                                    allow_private=request.allow_private)
