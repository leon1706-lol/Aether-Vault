"""Bringing a project in: plan it, run it, and run several one after the other. The engine does the work."""
from __future__ import annotations

import json
from pathlib import Path

from av_core.errors import AVError
from av_integrations.migration import dependencies, engine, explain, package
from av_integrations.migration import plan as plans
from av_integrations.migration.state import MigrationError, State
from av_plugin_sdk.errors import PluginError

from .. import contracts
from .refusals import guarded

_FAILURES = (MigrationError, PluginError, ValueError, OSError)


def options(request: contracts.PlanOptions, context) -> dict:
    """The command's flags as the options of a plan."""
    chosen = {name: request.chosen[name] for name in plans.OPTIONS}
    pairs = [value.partition("=") for value in chosen["rename"]]
    chosen["rename"] = {old: new for old, _, new in pairs}
    return guarded(lambda: plans.options(**chosen))


def make(request: contracts.MakePlan, context) -> dict:
    return guarded(lambda: engine.make_plan(request.location, request.name, request.options))


def write_plan(request: contracts.PreparedPlan, context) -> dict:
    """Writes `request.plan` to the file `request.root`."""
    guarded(lambda: Path(request.root).write_text(json.dumps(request.plan, indent=1, sort_keys=True) + "\n",
                                                  encoding="utf-8"))
    return request.plan


def read(request: contracts.ReadPlan, context) -> dict:
    """A plan file, or the id of a migration in this repository."""
    def load():
        if Path(request.what).is_file():
            found = json.loads(Path(request.what).read_text(encoding="utf-8-sig"))
        else:
            found = State(Path(request.root), request.what).plan()
        plans.validate(found)
        return found

    return guarded(load)


def views(request: contracts.PlanViews, context) -> dict:
    """What a plan means, in the views asked for: tree, graph, conflicts, impact."""
    root, plan, found = Path(request.root), request.plan, {}
    for view in request.views:
        if view == "tree":
            found[view] = guarded(lambda: explain.tree(plan))
        elif view == "graph":
            found[view] = guarded(lambda: explain.graph(plan))
            found["dependencies"] = guarded(lambda: explain.dependencies(plan))
        elif view == "conflicts":
            found[view] = guarded(lambda: explain.conflicts(root, plan))
        else:
            found[view] = guarded(lambda: explain.impact(root))
    return found


def prepare(request: contracts.PreparedPlan, context) -> dict:
    guarded(lambda: engine.prepare(Path(request.root), request.plan))
    return {"id": request.plan["id"]}


def run(request: contracts.RunMigration, context) -> dict:
    """`context.extra["progress"](done, total, item)` is told how far the copying is."""
    return guarded(lambda: engine.run(
        Path(request.root), request.migration_id, progress=context.extra.get("progress"),
        accept_failed=request.accept_failed, workers=request.workers, rate=request.rate, on_secret=request.on_secret,
        if_source_changed=request.if_source_changed, preview=request.preview))


def pending(request: contracts.OneMigration, context) -> dict:
    return {"steps": guarded(lambda: explain.pending(State(Path(request.root), request.migration_id)))}


def unfinished(request: contracts.Repository, context) -> dict:
    open_ones = [m["id"] for m in guarded(lambda: engine.history(Path(request.root)))
                 if m["state"] not in ("finalised", "rolled_back", "cancelled")]
    if len(open_ones) != 1:
        raise AVError("validation", "name the migration: " + (", ".join(open_ones) or "none is unfinished here"))
    return {"id": open_ones[0]}


def write_package(request: contracts.WritePackage, context) -> dict:
    return guarded(lambda: package.write(request.plan, Path(request.path), encrypt=request.encrypt,
                                         on_secret=request.on_secret))


def push(request: contracts.Repository, context) -> dict:
    from av_engine import sync

    return guarded(lambda: sync.push_queued(Path(request.root), remote=None, all_tags=False))


def _carry_out(request: contracts.SeveralProjects, location: str, plan: dict) -> dict:
    root = Path(location).resolve()
    try:
        if (root / ".av" / "migrations" / plan["id"]).is_dir() and State(root, plan["id"]).status == "finalised":
            # the same plan was carried out before and nothing changed since
            return {"location": location, "state": "finalised", "id": plan["id"], "commits": 0}
        engine.prepare(root, plan)
        report = engine.run(root, plan["id"], on_secret=request.on_secret, workers=request.workers, rate=request.rate,
                            accept_failed=request.accept_failed, if_source_changed=request.if_source_changed)
        if request.push_after and report["state"] == "finalised":
            from av_engine import sync

            sync.push_queued(root, remote=None, all_tags=False)
        return {"location": location, "state": report["state"], "id": plan["id"], "commits": report["commits"]}
    except _FAILURES as error:
        return {"location": location, "state": "failed", "id": plan["id"], "error": str(error)}


def several(request: contracts.SeveralProjects, context) -> dict:
    """Several projects one after the other, each into its own folder and what others need first; one failure does not
    stop the rest. `context.extra["circle"](paths)` hears of projects that need each other; `["confirm"](planned)` is
    asked once everything is planned."""
    if request.into:
        raise AVError("validation", "--into takes one project; several go each into their own folder")
    rows: list[dict] = []
    planned: list[tuple[str, dict]] = []
    ordered, circle = guarded(lambda: dependencies.arrange([Path(location) for location in request.locations]))
    circle = [str(path) for path in circle]
    if circle and context.extra.get("circle"):
        context.extra["circle"](circle)
    for location in (str(path) for path in ordered):
        try:
            if not Path(location).is_dir():
                raise MigrationError("several at once takes folders; move an address on its own")
            planned.append((location, engine.make_plan(location, "", request.options)))
        except _FAILURES as error:
            rows.append({"location": location, "state": "failed", "error": str(error)})
    if request.dry_run:
        rows += [{"location": location, "state": "planned", "id": plan["id"]} for location, plan in planned]
    else:
        confirm = context.extra.get("confirm")
        if confirm and not confirm(planned):
            return {"stopped": True}
        rows += [_carry_out(request, location, plan) for location, plan in planned]
    return {"projects": rows, "circle": circle, "planned": planned}


def diagnostics(repo_root: Path, migration_id: str) -> dict:
    """What a support bundle shows of one migration, names replaced."""
    try:
        return explain.diagnostics(State(repo_root, migration_id))
    except MigrationError as error:
        raise AVError("validation", str(error)) from None
