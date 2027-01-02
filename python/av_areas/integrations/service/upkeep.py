"""A migration that exists: where it stands, sync, cutover, take it back, and what the project still needs."""
from __future__ import annotations

from pathlib import Path

from av_core.errors import AVError
from av_engine import editions
from av_integrations.migration import engine, explain, suggest
from av_integrations.migration import report as reports
from av_integrations.migration import sync as syncing
from av_integrations.migration.state import State

from .. import contracts
from .refusals import guarded


def status(request: contracts.Repository, context) -> dict:
    return {"migrations": guarded(lambda: engine.history(Path(request.root)))}


def rounds(request: contracts.OneMigration, context) -> dict:
    return {"migration": request.migration_id,
            "rounds": guarded(lambda: State(Path(request.root), request.migration_id).get("rounds", []))}


def pause(request: contracts.OneMigration, context) -> dict:
    guarded(lambda: engine.pause(Path(request.root), request.migration_id))
    return {"id": request.migration_id}


def cancel(request: contracts.OneMigration, context) -> dict:
    guarded(lambda: engine.cancel(Path(request.root), request.migration_id))
    return {"id": request.migration_id}


def rollback(request: contracts.OneMigration, context) -> dict:
    """`context.extra["confirm"]()`, when given, ends the call to refuse."""
    confirm = context.extra.get("confirm")
    if confirm:
        confirm()
    return guarded(lambda: engine.rollback(Path(request.root), request.migration_id))


def report(request: contracts.ReportMigration, context) -> dict:
    """Why one file ended up as it did, source and result side by side, or the whole report."""
    root, migration_id = Path(request.root), request.migration_id
    if request.path:
        return {"path": request.path,
                "history": guarded(lambda: explain.why(State(root, migration_id), request.path))}
    if request.side_by_side:
        return guarded(lambda: explain.compare(State(root, migration_id)))
    return guarded(lambda: reports.build(State(root, migration_id)))


def hydrate(request: contracts.Hydrate, context) -> dict:
    result = guarded(lambda: engine.hydrate(Path(request.root), request.path))
    if result["problems"]:
        first = result["problems"][0]
        raise AVError("migration_incomplete",
                      f"{len(result['problems'])} not fetched; {first['item']}: {first['reason']}", result)
    return result


def sync(request: contracts.SyncMigration, context) -> dict:
    return guarded(lambda: syncing.sync(Path(request.root), request.migration_id, two_way=request.two_way,
                                        policy=request.conflicts, on_secret=request.on_secret))


def cutover(request: contracts.SyncMigration, context) -> dict:
    return guarded(lambda: syncing.cutover(Path(request.root), request.migration_id, on_secret=request.on_secret))


def suggestions(request: contracts.Suggest, context) -> dict:
    """What the moved project's scripts, CI and workflow files need, written as a patch. `found` is for `apply`."""
    root = Path(request.root)
    guarded(lambda: State(root, request.migration_id).status)
    found = guarded(lambda: suggest.build(root, lite=editions.is_lite()))
    patch = found.patch()
    if patch:
        guarded(lambda: (root / suggest.PATCH).write_bytes(patch.encode()))
    return {"data": {"files": sorted(found.changes), "notes": found.notes, "patch": suggest.PATCH if patch else "",
                     "commit": ""}, "diff": patch, "found": found}


def apply_suggestions(request: contracts.Suggest, context) -> dict:
    """Makes the changes of `context.extra["found"]` as one commit."""
    return {"commit": guarded(lambda: suggest.apply(Path(request.root), context.extra["found"]))}
