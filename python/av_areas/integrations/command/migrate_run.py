"""`av migrate`: bring a project from another tool into Aether-Vault. The work is in the area's operations; this module
asks, shows and returns exit codes."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

import click

from av_cli import frame, output
from av_cli.core import fail

from .. import area, contracts
from .migrate_common import (
    _at_terminal,
    _describe,
    _json,
    _options,
    _read_plan,
    _repo,
    _run,
    _target,
    plan_options,
)
from .migrate_look import discover_local, inspect_source, plan_group, scan_computer, sources, suggest_setup

__all__ = ["guided", "from_source", "run_plan", "resume", "hydrate", "status", "history", "sync", "cutover", "pause",
           "cancel", "rollback", "report_command", "plan_options", "run_options", "sources", "discover_local",
           "scan_computer", "suggest_setup", "inspect_source", "plan_group"]


def _isolate(context: click.Context, _option: click.Parameter, value: str | None) -> None:
    if value:
        from av_integrations.adapters import ISOLATE

        token = ISOLATE.set(value)
        context.call_on_close(lambda: ISOLATE.reset(token))


def run_options(function):
    for option in reversed([
        click.option("--into", type=click.Path(file_okay=False), help="Project folder to import into."),
        click.option("--yes", "-y", is_flag=True, help="Approve the plan without asking."),
        click.option("--dry-run", is_flag=True, help="Show the plan and stop."),
        click.option("--on-secret", type=click.Choice(["exclude", "redact", "import"]),
                     help="What to do with files that hold a password or key. Without it the run stops and asks."),
        click.option("--if-source-changed", type=click.Choice(["stop", "pin", "include"]), default="pin",
                     help="The source moved after the plan: stop, keep to the planned revisions, or take the newer too."),
        click.option("--accept-failed", multiple=True, help="Finish although these paths failed (patterns)."),
        click.option("--workers", type=click.IntRange(1, 32), default=4),
        click.option("--limit-rate", "rate", type=float, default=0, help="Bytes a second; 0 is unlimited."),
        click.option("--push", "push_after", is_flag=True, help="Send the result to the registry when it is done."),
        click.option("--progress", "show_progress", is_flag=True, help="With --output json: one JSON line per step."),
        click.option("--preview", type=click.Path(file_okay=False),
                     help="Stop before any branch is moved and mount the result read-only here (AV Driver)."),
        click.option("--isolate", type=click.Choice(["docker"]), expose_value=False, callback=_isolate,
                     help="Run plugins from others in a container (no access to local folders)."),
    ]):
        function = option(function)
    return function


def _summary(report: dict, root: Path) -> str:
    counts = ", ".join(f"{number} {name}" for name, number in report["counts"].items() if number)
    lines = [f"{report['id']}: {report['state']} ({counts or 'no files'})",
             f"  {report['commits']} commits, {output.size_text(report['bytes'])} copied, into {root}"]
    lines += [f"  {ref}  (from {name})" for name, ref in sorted(report["refs"].items())]
    lines += [f"  {o['state']}: {o['path']} ({o['reason']})" for o in report["open"][:20]]
    heads = [ref.split("/", 2)[2] for ref in sorted(report["refs"].values()) if ref.startswith("refs/heads/")]
    if report["state"] == "finalised" and heads and not any(p.name != ".av" for p in root.iterdir()):
        lines.append(f"  no files are checked out yet: cd there and run av checkout {'main' if 'main' in heads else heads[0]}")
    lines.append(f"  full report: av migrate report {report['id']}")
    return "\n".join(lines)


def _progress(show_lines: bool):
    last = [-1]

    def report(done: int, total: int, item: str) -> None:
        percent = int(done * 100 / total) if total else 100
        if percent == last[0]:
            return
        last[0] = percent
        if _json():
            if show_lines:
                click.echo(json.dumps({"progress": {"bytes": done, "total": total}}))
        elif sys.stderr.isatty():
            click.echo(f"\r  copying {percent}%", nl=percent >= 100, err=True)

    return report


def _ask_about_secrets(secrets: list[dict]) -> str:
    click.echo("These files hold what looks like a password or key:")
    for found in secrets[:40]:
        click.echo(f"  {found['path']} line {found['line']}: {found['kind']}")
    return click.prompt("Leave them out, blank the secrets, import as they are, or stop",
                        type=click.Choice(["exclude", "redact", "import", "stop"]), default="stop")


def _execute(command: str, root: str, migration_id: str, *, on_secret: str | None, accept_failed: tuple[str, ...],
             workers: int, rate: float, push_after: bool, show_progress: bool, if_source_changed: str = "pin",
             preview: str | None = None) -> None:
    if preview:
        from av_cli.driver_frame import require_driver

        api = require_driver()  # before anything is copied

    def go(action: str | None):
        request = contracts.RunMigration(root, migration_id, accept_failed, workers, rate, action or "",
                                         if_source_changed, bool(preview))
        return _run(command, area.RUN_MIGRATION, request, progress=_progress(show_progress))

    report = go(on_secret)
    if report["secrets"] and report["state"] == "paused" and not _json() and _at_terminal():
        answer = _ask_about_secrets(report["secrets"])
        if answer != "stop":
            report = go(answer)
    if preview and report.get("waiting"):
        from av_cli.driver_frame import guard as mounting

        branches = [move for move in report["waiting"] if move[1].startswith("refs/heads/")]
        chosen = next((m for m in branches if m[1] == "refs/heads/main"), (branches or report["waiting"])[0])
        mounting(lambda: api.mount(preview, root, repo=root, ref=chosen[2], mode="read-only"))
        output.finish(f"migrate {command}", {**report, "preview": preview}, f"{chosen[1]} as it would be is mounted read-only at {preview}. No branch or tag has moved.\n"
              f"  `av fs unmount {preview}` closes it; `av migrate resume {migration_id}` finishes, "
              f"`av migrate cancel {migration_id}` drops it.")
        return
    if report["state"] != "finalised":
        if report["secrets"]:
            why = (f"{len(report['secrets'])} secrets found; nothing was moved. Run `av migrate resume {migration_id} "
                   "--on-secret exclude|redact|import`")
        elif report["state"] == "paused":
            why = f"paused; `av migrate resume {migration_id}` continues"
        else:
            why = (f"{report['counts']['failed']} files failed; `av migrate resume {migration_id}` tries them again, "
                   "`--accept-failed PATTERN` finishes without them")
        fail(None, "migration_incomplete", why, command=f"migrate {command}", data=report)
    text = _summary(report, Path(root))
    if push_after:
        report = {**report, "push": _run(command, area.PUSH_MIGRATED, contracts.Repository(root))}
        text += "\n  sent to the registry" if not report["push"].get("still_queued") else "\n  queued for `av push`"
    output.finish(f"migrate {command}", report, text)


def _solve(command: str, root: Path, plan: dict, location: str, name: str) -> dict:
    """Asks, one by one, what each taken or changed branch and tag name should be; a new answer makes a new plan."""
    renamed = dict(plan["options"]["rename"])
    found = _run(command, area.PLAN_VIEWS, contracts.PlanViews(str(root), plan, ("conflicts",)))["conflicts"]
    for conflict in found:
        if conflict["kind"] in ("name", "exists"):
            click.echo(f"{conflict['name']} {conflict['reason']}")
            answer = click.prompt("  another name (Enter keeps this)", default="", show_default=False).strip()
            if answer:
                renamed[conflict["source"]] = answer
    if renamed == plan["options"]["rename"]:
        return plan
    chosen = {**plan["options"], "rename": renamed}
    return _run(command, area.MAKE_PLAN, contracts.MakePlan(location, name, chosen))


def _start(command: str, location: str, name: str, chosen: dict[str, Any], found: dict[str, Any]) -> None:
    """Plan, show, ask, run."""
    plan = _run(command, area.MAKE_PLAN, contracts.MakePlan(location, name, chosen))
    root = _target(found["into"], plan["source"]["location"])
    if found["dry_run"]:
        shown = {"plan": plan, "into": str(root)}
        if found.get("views"):  # the desktop's plan tabs
            request = contracts.PlanViews(str(root), plan, ("tree", "graph", "conflicts", "impact"))
            shown["views"] = _run(command, area.PLAN_VIEWS, request)
        output.finish(f"migrate {command}", shown, _describe(plan) + f"\n  into {root}")
        return
    if not found["yes"]:
        if _json() or not _at_terminal():
            fail(None, "validation", "approve the plan with --yes (see it with --dry-run)", command=f"migrate {command}")
        click.echo(_describe(plan))
        plan = _solve(command, root, plan, location, name)
        if not click.confirm(f"Import into {root}?", default=False):
            click.echo("Nothing was changed.")
            return
    _run(command, area.PREPARE_MIGRATION, contracts.PreparedPlan(str(root), plan))
    _execute(command, str(root), plan["id"], **{k: found[k] for k in
             ("on_secret", "accept_failed", "workers", "rate", "push_after", "show_progress", "if_source_changed",
              "preview")})


def _several(locations: tuple[str, ...], chosen: dict[str, Any], found: dict[str, Any]) -> None:
    command = "migrate guided"

    def planned_text(planned) -> str:
        return "\n".join(f"{_describe(plan)}\n  into {Path(location).resolve()}" for location, plan in planned)

    def circle(paths: list[str]) -> None:
        if not _json():
            click.echo(f"These need each other in a circle and keep the order given: {', '.join(paths)}")

    def confirm(planned) -> bool:
        if found["yes"]:
            return True
        if _json() or not _at_terminal():
            fail(None, "validation", "approve the plans with --yes (see them with --dry-run)", command=command)
        click.echo(planned_text(planned))
        if click.confirm(f"Import these {len(planned)} project(s)?", default=False):
            return True
        click.echo("Nothing was changed.")
        return False

    request = contracts.SeveralProjects(
        locations, chosen, found["into"], found["dry_run"], found["on_secret"] or "", found["workers"], found["rate"],
        found["accept_failed"], found["if_source_changed"], found["push_after"])
    done = frame.run(area.RUN_SEVERAL, request, command=command, circle=circle, confirm=confirm)
    if done.get("stopped"):
        return
    rows = done["projects"]
    lines = [f"{r['state']:<11} {r['location']}" + (f": {r['error']}" if "error" in r else
             f"  (av migrate resume {r['id']})" if r["state"] in ("paused", "incomplete") else "") for r in rows]
    open_ones = [r for r in rows if r["state"] not in ("finalised", "planned")]
    data = {"projects": rows, "circle": done["circle"]}
    if open_ones:
        fail(None, "migration_incomplete", f"{len(open_ones)} of {len(rows)} did not finish:\n" + "\n".join(lines),
             command=command, data=data)
    shown = [planned_text(done["planned"])] if found["dry_run"] else []
    output.finish(command, data, "\n".join(shown + lines))


@click.command("guided", hidden=True)
@click.argument("locations", nargs=-1, required=True)
@plan_options
@run_options
@click.option("--views", is_flag=True, help="With --dry-run and --output json: what `plan show` can tell, too.")
def guided(locations: tuple[str, ...], **found: Any) -> None:
    """Recognise each LOCATION, show the plan, ask, and import it (`av migrate PATH_OR_URL ...`)."""
    if len(locations) > 1:
        _several(locations, _options(found), found)
        return
    _start("guided", locations[0], "", _options(found), found)


@click.command("from")
@click.argument("name")
@click.argument("location")
@click.option("--package", "package_file", type=click.Path(dir_okay=False),
              help="Write a signed offline package instead of importing; bring it in with `av migrate from package FILE`.")
@click.option("--encrypt", is_flag=True, help="Encrypt the package with the passphrase in $AV_BACKUP_PASSPHRASE.")
@plan_options
@run_options
def from_source(name: str, location: str, package_file: str | None, encrypt: bool, **found: Any) -> None:
    """Import from a named source: av migrate from mlflow ./mlruns"""
    if encrypt and not package_file:
        raise click.UsageError("--encrypt goes with --package FILE")
    if not package_file:
        _start("from", location, name, _options(found), found)
        return
    plan = _run("from", area.MAKE_PLAN, contracts.MakePlan(location, name, _options(found)))

    def write(action: str | None):
        request = contracts.WritePackage(plan, package_file, encrypt, action or "")
        return _run("from", area.WRITE_PACKAGE, request)

    made = write(found["on_secret"])
    if made["secrets"] and "files" not in made and not _json() and _at_terminal():
        answer = _ask_about_secrets(made["secrets"])
        if answer != "stop":
            made = write(answer)
    if "files" not in made:
        fail(None, "migration_incomplete", f"{len(made['secrets'])} secrets found; no package was written. Give "
             "--on-secret exclude|redact|import", command="migrate from", data=made)
    output.finish("migrate from", made, f"{', '.join(made['files'])}: {made['revisions']} revisions, {made['contents']} files,"
                        f" signed with {made['signed_with']}" + (", encrypted" if made["encrypted"] else ""))


def _unfinished(command: str, root: str) -> str:
    return _run(command, area.UNFINISHED_MIGRATION, contracts.Repository(root))["id"]


@click.command("run")
@click.argument("what", metavar="[PLAN_OR_ID]", required=False)
@run_options
def run_plan(what: str | None, **found: Any) -> None:
    """Run a plan file, or continue a migration."""
    if what and Path(what).is_file():
        plan = _read_plan("run", what, None)
        root = str(_target(found["into"], plan["source"]["location"]))
        if found["dry_run"]:
            output.finish("migrate run", {"plan": plan, "into": root}, _describe(plan) + f"\n  into {root}")
            return
        if not found["yes"]:
            if _json() or not _at_terminal():
                fail(None, "validation", "approve the plan with --yes", command="migrate run")
            click.echo(_describe(plan))
            if not click.confirm(f"Import into {root}?", default=False):
                click.echo("Nothing was changed.")
                return
        _run("run", area.PREPARE_MIGRATION, contracts.PreparedPlan(root, plan))
        migration_id = plan["id"]
    else:
        root = _repo("run", found["into"])
        migration_id = what or _unfinished("run", root)
        if found["dry_run"]:
            plan = _read_plan("run", migration_id, root)
            output.finish("migrate run", {"plan": plan, "into": root}, _describe(plan))
            return
    _execute("run", root, migration_id, **{k: found[k] for k in
             ("on_secret", "accept_failed", "workers", "rate", "push_after", "show_progress", "if_source_changed",
              "preview")})


@click.command("resume")
@click.argument("migration_id", required=False)
@run_options
def resume(migration_id: str | None, **found: Any) -> None:
    """Continue a paused or incomplete migration."""
    root = _repo("resume", found["into"])
    identifier = migration_id or _unfinished("resume", root)
    if not _json():
        for step in _run("resume", area.PENDING_STEPS, contracts.OneMigration(root, identifier))["steps"]:
            click.echo(f"  will {step['what']}: {step['detail']}")
    _execute("resume", root, identifier, **{k: found[k] for k in
             ("on_secret", "accept_failed", "workers", "rate", "push_after", "show_progress", "if_source_changed",
              "preview")})


def _into(function):
    return click.option("--into", type=click.Path(file_okay=False), help="Project folder (default: here).")(function)


@click.command("hydrate")
@click.argument("path", default="")
@_into
def hydrate(path: str, into: str | None) -> None:
    """Fetch the files that were only referenced (all, or those below PATH) into the working tree."""
    result = _run("hydrate", area.HYDRATE, contracts.Hydrate(_repo("hydrate", into), path))
    text = "\n".join(result["fetched"]) or "Nothing to fetch in the working tree; `av checkout` the branch first."
    output.finish("migrate hydrate", result, text)


@click.command("status")
@click.argument("migration_id", required=False)
@_into
def status(migration_id: str | None, into: str | None) -> None:
    """Where the migrations of this repository stand."""
    root = _repo("status", into)
    every = _run("status", area.MIGRATION_STATUS, contracts.Repository(root))["migrations"]
    rows = [m for m in every if not migration_id or m["id"] == migration_id]
    if migration_id and not rows:
        fail(None, "validation", f"no migration {migration_id} here", command="migrate status")
    text = "\n".join(f"{m['id']}  {m['state']:<11} {m['source']['platform']} {m['source']['location']}" for m in rows)
    output.finish("migrate status", {"migrations": rows}, text or "No migration here yet.")


def _round_text(entry: dict) -> str:
    lines = [f"{entry['at']}  " + ("two-way" if entry["two_way"] else "from the source") + f", conflicts: {entry['policy']}"]
    for change in entry["changes"]:
        more = "".join(f", {key} {value}" for key, value in sorted(change.items()) if key not in ("name", "decision", "ref"))
        lines.append(f"  {change['name']}: {change['decision']}{more}")
    return "\n".join(lines + ([] if entry["changes"] else ["  nothing new"]))


@click.command("history")
@click.argument("migration_id", required=False)
@_into
def history(migration_id: str | None, into: str | None) -> None:
    """Every migration of this repository; with an ID, every round of its syncs."""
    root = _repo("history", into)
    if migration_id:
        seen = _run("history", area.SYNC_ROUNDS, contracts.OneMigration(root, migration_id))
        output.finish("migrate history", seen, "\n".join(map(_round_text, seen["rounds"])) or "No sync yet; `av migrate sync` does one.")
        return
    found = _run("history", area.MIGRATION_STATUS, contracts.Repository(root))
    text = "\n".join(f"{m['id']}  {m['state']:<11} {m['revisions']} revisions, {output.size_text(m['bytes'])}  "
                     f"{m['source']['location']}" for m in found["migrations"])
    output.finish("migrate history", found, text or "No migration here yet.")


@click.command("sync")
@click.argument("migration_id")
@click.option("--two-way", is_flag=True, help="Also send what is new here back (Git, Hugging Face, buckets).")
@click.option("--conflicts", type=click.Choice(["branch", "source", "av", "ask"]), default="branch", show_default=True,
              help="Changed on both sides: keep the other side on a branch, take the source's, take ours, or only say so.")
@click.option("--on-secret", type=click.Choice(["exclude", "redact", "import"]),
              help="What to do with a password or key in what is new; remembered for later rounds.")
@click.option("--watch", type=click.IntRange(1, 10080), help="Do it again every N minutes until stopped.")
@_into
def sync(migration_id: str, two_way: bool, conflicts: str, on_secret: str | None, watch: int | None,
         into: str | None) -> None:
    """Fetch what is new in the source of a finished migration. Nothing is overwritten without being kept."""
    request = contracts.SyncMigration(_repo("sync", into), migration_id, two_way, conflicts, on_secret or "")
    while True:
        result = _run("sync", area.SYNC_MIGRATION, request)
        output.finish("migrate sync", result, _round_text(result))
        if not watch:
            return
        time.sleep(watch * 60)


@click.command("cutover")
@click.argument("migration_id")
@click.option("--on-secret", type=click.Choice(["exclude", "redact", "import"]),
              help="What to do with a password or key in what is new; remembered for later rounds.")
@_into
def cutover(migration_id: str, on_secret: str | None, into: str | None) -> None:
    """One last sync and check, then stop reading the source. Nothing in the source is changed."""
    request = contracts.SyncMigration(_repo("cutover", into), migration_id, on_secret=on_secret or "")
    result = _run("cutover", area.CUTOVER, request)
    lines = ["Cut over." if result["final"] else "Not cut over: solve these first."]
    lines += [f"  {c['name']}: {c['decision']}" for c in result["open"]]
    lines += [f"  {p['item']}: {p['reason']}" for p in result["problems"]]
    lines += [f"  still names the old place: {name}" for name in result["still_points_to_the_source"]]
    lines += [f"Next: {step}" for step in result["next"] if result["final"]]
    if not result["final"]:
        fail(None, "migration_incomplete", "\n".join(lines), command="migrate cutover", data=result)
    output.finish("migrate cutover", result, "\n".join(lines))


@click.command("pause")
@click.argument("migration_id")
@_into
def pause(migration_id: str, into: str | None) -> None:
    """Ask a running migration to stop after the revision it is copying."""
    asked = _run("pause", area.PAUSE_MIGRATION, contracts.OneMigration(_repo("pause", into), migration_id))
    output.finish("migrate pause", asked, f"{migration_id} will pause.")


@click.command("cancel")
@click.argument("migration_id")
@_into
def cancel(migration_id: str, into: str | None) -> None:
    """Give up an unfinished migration and remove what it added."""
    gone = _run("cancel", area.CANCEL_MIGRATION, contracts.OneMigration(_repo("cancel", into), migration_id))
    output.finish("migrate cancel", gone, f"{migration_id} was removed; `av gc --local` frees the space.")


@click.command("rollback")
@click.argument("migration_id")
@click.option("--yes", "-y", is_flag=True)
@_into
def rollback(migration_id: str, yes: bool, into: str | None) -> None:
    """Take a finished migration back: branches and tags return, its commits are removed."""
    root = _repo("rollback", into)

    def confirm() -> None:
        if not yes and (_json() or not _at_terminal()
                        or not click.confirm(f"Remove the commits of {migration_id} from {root}?", default=False)):
            fail(None, "validation", "confirm with --yes", command="migrate rollback")

    report = _run("rollback", area.ROLLBACK_MIGRATION, contracts.OneMigration(root, migration_id), confirm=confirm)
    output.finish("migrate rollback", report, f"{migration_id} was rolled back; `av gc --local` frees the space.")


@click.command("report")
@click.argument("migration_id")
@click.option("--format", "form", type=click.Choice(["md", "json", "html"]), default="md")
@click.option("--explain", "path", help="Why this file was copied, changed, left out or referenced.")
@click.option("--compare", "side_by_side", is_flag=True, help="The source and the result side by side.")
@_into
def report_command(migration_id: str, form: str, path: str | None, side_by_side: bool, into: str | None) -> None:
    """The report of a migration."""
    request = contracts.ReportMigration(_repo("report", into), migration_id, path, side_by_side)
    found = _run("report", area.MIGRATION_REPORT, request)
    if path:
        output.finish("migrate report", found, "\n".join(
            f"{h['revision'][:12]}: {h['state']} - {h['reason']} (transferred {'yes' if h['transferred'] else 'no'}, "
            f"verified {'yes' if h['verified'] else 'no'})" for h in found["history"]))
        return
    if side_by_side:
        lines = [f"{name:10} source {found[name]['source']:>10}  result {found[name]['result']:>10}"
                 for name in ("files", "revisions", "refs", "bytes")]
        lines += [f"renamed: {name} -> {ref}" for name, ref in found["renamed"].items()]
        lines += [f"not copied: {name}" for name in found["not_copied"][:200]]
        output.finish("migrate report", found, "\n".join(lines))
        return
    if _json() or form == "json":
        output.finish("migrate report", found, json.dumps(found, indent=1, sort_keys=True))
    else:
        from av_integrations.migration import report as reports

        click.echo(reports.html(found) if form == "html" else reports.markdown(found), nl=False)
