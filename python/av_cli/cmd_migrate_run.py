"""`av migrate`: bring a project from another tool into Aether-Vault. The work is in `av_integrations.migration`; this
module asks, shows and returns exit codes."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

import click

from av_engine.repo import find_repo_root

from .core import current_output_mode, fail
from . import output


def _json() -> bool:
    return current_output_mode() == "json"


def _at_terminal() -> bool:
    from . import ui

    return ui.can_ask()


def _call(command: str, work):
    """Runs `work` and turns the engine's and the adapters' errors into the CLI's."""
    from av_integrations.migration.state import MigrationError
    from av_integrations.plugins import PluginRefused
    from av_plugin_sdk.errors import PluginError

    try:
        return work()
    except PluginRefused as error:
        fail(None, "plugin_refused", f"{error.message} {error.next_step}".strip(), command=f"migrate {command}",
             data={"reason": error.reason})
    except MigrationError as error:
        fail(None, "validation", str(error), command=f"migrate {command}")
    except PluginError as error:
        fail(None, "validation", f"{error.message} {error.next_step}".strip(), command=f"migrate {command}")
    except (ValueError, OSError) as error:
        fail(None, "validation", str(error), command=f"migrate {command}")


def _target(into: str | None, location: str = "") -> Path:
    """`--into`, else the repository we are in, else the folder being moved, else here."""
    if into:
        return Path(into).resolve()
    found = find_repo_root()
    if found:
        return found
    return Path(location).resolve() if location and Path(location).is_dir() else Path.cwd()


def _repo(command: str, into: str | None) -> Path:
    root = _target(into)
    if not (root / ".av").is_dir():
        fail(None, "not_a_repo", f"{root} is not an Aether-Vault repository", command=f"migrate {command}")
    return root


def plan_options(function):
    """What both `plan` and `run` let you choose."""
    for option in reversed([
        click.option("--snapshot", "mode", flag_value="snapshot", help="Only the newest of every branch and tag."),
        click.option("--history", "mode", flag_value="history", default=True, help="Everything (the default)."),
        click.option("--reference", "mode", flag_value="reference", help="Copy nothing; note where each file is."),
        click.option("--hybrid", "mode", flag_value="hybrid", help="Copy the newest, reference older history."),
        click.option("--select", "select", multiple=True, help="Take only names that match (repeatable)."),
        click.option("--since", default="", help="Only what is newer than this time (ISO 8601)."),
        click.option("--verify", type=click.Choice(["full", "sample", "none"]), default="full"),
        click.option("--connection", default="", help="One of your `av connection` entries, for signing in."),
        click.option("--rename", "rename", multiple=True, metavar="heads/OLD=NEW",
                     help="Give a branch or tag another name here (repeatable)."),
    ]):
        function = option(function)
    return function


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


def _options(found: dict[str, Any]) -> dict[str, Any]:
    from av_integrations.migration import plan as plans

    chosen = {name: found[name] for name in plans.OPTIONS}
    pairs = [value.partition("=") for value in chosen["rename"]]
    chosen["rename"] = {old: new for old, _, new in pairs}
    return _call("plan", lambda: plans.options(**chosen))


def _describe(plan: dict) -> str:
    source = plan["source"]
    low, high = plan.get("estimate", {}).get("seconds", [0, 0])
    lines = [f"Plan {plan['id']}: {source['platform']} at {source['location']}",
             f"  {plan['revisions']} revisions, {plan['files']} files, {output.size_text(plan['bytes'])} to copy",
             f"  about {low} to {high} seconds; the source is only read"]
    if plan["refs"]:
        lines.append("  branches and tags: " + ", ".join(plan["refs"][:12]) + (" ..." if len(plan["refs"]) > 12 else ""))
    lines += [f"  left out: {entry['path']} ({entry['reason']})" for entry in plan["left_out"][:20]]
    lines += [f"  note: {w['message']} {w.get('item', '')}".rstrip() for w in plan["warnings"][:20]]
    advice = plan.get("advice")
    if advice:
        lines.append(f"  recommended: --{advice['mode']}, because {advice['why']}")
        lines.append(f"  read by {advice['adapter']}")
        lines.append(f"  needs: {'; '.join(advice.get('needs', []))}")
        lines.append(f"  downtime: {advice.get('downtime', 'none')}")
        if advice["network_bytes"]:
            lines.append(f"  about {advice['requests']} requests and {output.size_text(advice['network_bytes'])} of traffic")
        lines += [f"  {c['confidence']}: {c['what']} ({c['why']})" for c in advice["confidence"]]
        if advice["not_taken"]:
            lines.append("  not taken over: " + ", ".join(advice["not_taken"]))
    lines += [f"  not encrypted on the way: {step['where']}" for step in plan.get("data_path", [])
              if step["encrypted"] is False]
    return "\n".join(lines)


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


def _execute(command: str, root: Path, migration_id: str, *, on_secret: str | None, accept_failed: tuple[str, ...],
             workers: int, rate: float, push_after: bool, show_progress: bool, if_source_changed: str = "pin",
             preview: str | None = None) -> None:
    from av_integrations.migration import engine

    if preview:
        from .cmd_driver import require_driver

        api = require_driver()  # before anything is copied
    def go(action: str | None):
        return _call(command, lambda: engine.run(
            root, migration_id, progress=_progress(show_progress), accept_failed=accept_failed, workers=workers,
            rate=rate, on_secret=action or "", if_source_changed=if_source_changed, preview=bool(preview)))

    report = go(on_secret)
    if report["secrets"] and report["state"] == "paused" and not _json() and _at_terminal():
        answer = _ask_about_secrets(report["secrets"])
        if answer != "stop":
            report = go(answer)
    if preview and report.get("waiting"):
        from .cmd_driver import _guard as mounting

        branches = [move for move in report["waiting"] if move[1].startswith("refs/heads/")]
        chosen = next((m for m in branches if m[1] == "refs/heads/main"), (branches or report["waiting"])[0])
        mounting(lambda: api.mount(preview, str(root), repo=str(root), ref=chosen[2], mode="read-only"))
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
    text = _summary(report, root)
    if push_after:
        from av_sdk import Repo

        with Repo(root) as repository:
            report = {**report, "push": _call(command, repository.push)}
        text += "\n  sent to the registry" if not report["push"].get("still_queued") else "\n  queued for `av push`"
    output.finish(f"migrate {command}", report, text)


def _solve(command: str, root: Path, plan: dict, location: str, name: str) -> dict:
    """Asks, one by one, what each taken or changed branch and tag name should be; a new answer makes a new plan."""
    from av_integrations.migration import engine, explain

    renamed = dict(plan["options"]["rename"])
    for found in explain.conflicts(root, plan):
        if found["kind"] in ("name", "exists"):
            click.echo(f"{found['name']} {found['reason']}")
            answer = click.prompt("  another name (Enter keeps this)", default="", show_default=False).strip()
            if answer:
                renamed[found["source"]] = answer
    if renamed == plan["options"]["rename"]:
        return plan
    chosen = {**plan["options"], "rename": renamed}
    return _call(command, lambda: engine.make_plan(location, name, chosen))


def _start(command: str, location: str, name: str, chosen: dict[str, Any], found: dict[str, Any]) -> None:
    """Plan, show, ask, run."""
    from av_integrations.migration import engine

    plan = _call(command, lambda: engine.make_plan(location, name, chosen))
    root = _target(found["into"], plan["source"]["location"])
    if found["dry_run"]:
        shown = {"plan": plan, "into": str(root)}
        if found.get("views"):  # the desktop's plan tabs
            from av_integrations.migration import explain

            shown["views"] = _call(command, lambda: {
                "tree": explain.tree(plan), "graph": explain.graph(plan), "dependencies": explain.dependencies(plan),
                "conflicts": explain.conflicts(root, plan),
                "impact": explain.impact(root)})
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
    _call(command, lambda: engine.prepare(root, plan))
    _execute(command, root, plan["id"], **{k: found[k] for k in
             ("on_secret", "accept_failed", "workers", "rate", "push_after", "show_progress", "if_source_changed",
              "preview")})


def _several(locations: tuple[str, ...], chosen: dict[str, Any], found: dict[str, Any]) -> None:
    """Several projects one after the other, each into its own folder and what others need first; one failure does not
    stop the rest."""
    from av_integrations.migration import dependencies, engine
    from av_integrations.migration.state import MigrationError, State
    from av_plugin_sdk.errors import PluginError

    command = "migrate guided"
    if found["into"]:
        fail(None, "validation", "--into takes one project; several go each into their own folder", command=command)
    rows: list[dict[str, Any]] = []
    plans = []
    ordered, circle = _call(command, lambda: dependencies.arrange([Path(location) for location in locations]))
    locations = tuple(str(path) for path in ordered)
    if circle and not _json():
        click.echo(f"These need each other in a circle and keep the order given: {', '.join(map(str, circle))}")
    for location in locations:
        try:
            if not Path(location).is_dir():
                raise MigrationError("several at once takes folders; move an address on its own")
            plans.append((location, engine.make_plan(location, "", chosen)))
        except (MigrationError, PluginError, ValueError, OSError) as error:
            rows.append({"location": location, "state": "failed", "error": str(error)})
    shown = "\n".join(f"{_describe(plan)}\n  into {Path(location).resolve()}" for location, plan in plans)
    if not found["dry_run"]:
        if not found["yes"]:
            if _json() or not _at_terminal():
                fail(None, "validation", "approve the plans with --yes (see them with --dry-run)", command=command)
            click.echo(shown)
            if not click.confirm(f"Import these {len(plans)} project(s)?", default=False):
                click.echo("Nothing was changed.")
                return
        for location, plan in plans:
            root = Path(location).resolve()
            try:
                if (root / ".av" / "migrations" / plan["id"]).is_dir() and State(root, plan["id"]).status == "finalised":
                    rows.append({"location": location, "state": "finalised", "id": plan["id"], "commits": 0})
                    continue  # the same plan was carried out before and nothing changed since
                engine.prepare(root, plan)
                report = engine.run(root, plan["id"], on_secret=found["on_secret"] or "", workers=found["workers"],
                                    rate=found["rate"], accept_failed=found["accept_failed"],
                                    if_source_changed=found["if_source_changed"])
                if found["push_after"] and report["state"] == "finalised":
                    from av_sdk import Repo

                    with Repo(root) as repository:
                        repository.push()
                rows.append({"location": location, "state": report["state"], "id": plan["id"],
                             "commits": report["commits"]})
            except (MigrationError, PluginError, ValueError, OSError) as error:
                rows.append({"location": location, "state": "failed", "id": plan["id"], "error": str(error)})
    else:
        rows += [{"location": location, "state": "planned", "id": plan["id"]} for location, plan in plans]
    lines = [f"{r['state']:<11} {r['location']}" + (f": {r['error']}" if "error" in r else
             f"  (av migrate resume {r['id']})" if r["state"] in ("paused", "incomplete") else "") for r in rows]
    open_ones = [r for r in rows if r["state"] not in ("finalised", "planned")]
    if open_ones:
        fail(None, "migration_incomplete", f"{len(open_ones)} of {len(rows)} did not finish:\n" + "\n".join(lines),
             command=command, data={"projects": rows, "circle": [str(p) for p in circle]})
    output.finish("migrate guided", {"projects": rows, "circle": [str(p) for p in circle]}, "\n".join(([shown] if found["dry_run"] else []) + lines))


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
    from av_integrations.migration import engine, package

    plan = _call("from", lambda: engine.make_plan(location, name, _options(found)))
    def write(action: str | None):
        return _call("from", lambda: package.write(plan, Path(package_file), encrypt=encrypt, on_secret=action or ""))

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


@click.command("sources")
def sources() -> None:
    """Every source `av migrate` can read."""
    from av_integrations import adapters

    rows = [{"name": name, "levels": sorted({f.source for f in getattr(cls, "MAPPING", ())}),
             "about": (cls.__doc__ or "").split("\n")[0].strip()} for name, cls in sorted(adapters.SOURCES.items())]
    rows += [{"name": name, "levels": [], "about": "installed plugin"}
             for name in _call("sources", adapters.installed_sources)]
    output.finish("migrate sources", {"sources": rows}, "\n".join(f"{r['name']:<14} {r['about']}" for r in rows))


@click.command("discover")
@click.argument("path", default=".", type=click.Path(exists=True, file_okay=False))
def discover_local(path: str) -> None:
    """Which tools' data is in PATH and the folders right below it. Nothing is changed."""
    from av_integrations import adapters

    base = Path(path).resolve()
    rows = []
    for folder in [base, *sorted(p for p in base.iterdir() if p.is_dir() and not p.name.startswith("."))]:
        for name in adapters.SOURCES:
            if name == "folder":
                continue
            found = _call("discover", lambda n=name, f=folder: adapters.create(n).detect(str(f)))
            if found:
                rows.append({"path": str(folder), "source": name, "confidence": found.confidence,
                             "details": dict(found.details)})
    text = "\n".join(f"{r['source']:<14} {r['path']}" for r in rows) or "No other tool's data found; " \
        "`av migrate PATH` takes a plain folder too."
    output.finish("migrate discover", {"found": rows}, text)


@click.command("scan")
@click.argument("folders", nargs=-1, type=click.Path(exists=True, file_okay=False))
@click.option("--only", is_flag=True, help="Look only in the folders named, not in the tools' usual places.")
def scan_computer(folders: tuple[str, ...], only: bool) -> None:
    """Everything on this computer that could move: each tool's usual place, and FOLDERS. Nothing is changed."""
    from av_integrations.migration import scan

    rows = _call("scan", lambda: scan.scan([Path(f).resolve() for f in folders], usual=not only))
    lines = [f"{output.size_text(r['bytes']):>10}{'+' if r['at_least'] else ' '} {r['source']:<13}{'in AV ' if r['in_av'] else ''}"
             f"{r['path']}\n{'':>26}{r['command']}" for r in rows]
    output.finish("migrate scan", {"found": rows}, "\n".join(lines) or "Nothing found. `av migrate scan FOLDER` looks in your own folders.")


@click.command("suggest")
@click.argument("migration_id")
@click.option("--into", type=click.Path(file_okay=False), help="Project folder.")
@click.option("--apply", "apply_it", is_flag=True, help="Make the changes, as one commit.")
@click.option("--yes", "-y", is_flag=True, help="With --apply: do not ask.")
def suggest_setup(migration_id: str, into: str | None, apply_it: bool, yes: bool) -> None:
    """Write av-setup.patch: what a moved project's scripts, CI and workflow files need. Changes nothing by itself."""
    from av_engine import editions
    from av_integrations.migration import suggest
    from av_integrations.migration.state import State

    root = _repo("suggest", into)
    _call("suggest", lambda: State(root, migration_id).status)
    found = _call("suggest", lambda: suggest.build(root, lite=editions.is_lite()))
    patch = found.patch()
    if patch:
        _call("suggest", lambda: (root / suggest.PATCH).write_bytes(patch.encode()))
    data = {"files": sorted(found.changes), "notes": found.notes, "patch": suggest.PATCH if patch else "", "commit": ""}
    notes = "\n".join(f"  not changed: {note}" for note in found.notes)
    text = f"{patch}\n{notes}".strip() or "Nothing to change."
    if apply_it and patch:
        if not yes:
            if _json() or not _at_terminal():
                fail(None, "validation", "approve the changes with --apply --yes", command="migrate suggest")
            click.echo(text)
            if not click.confirm("Make these changes as one commit?", default=False):
                click.echo("Nothing was changed.")
                return
        data["commit"] = _call("suggest", lambda: suggest.apply(root, found))
        text = f"{len(found.changes)} file(s) changed in commit {data['commit'][:12]}; `av revert` undoes it."
    elif patch:
        text += f"\n\nWritten to {root / suggest.PATCH}. `--apply` makes the changes."
    output.finish("migrate suggest", data, text)


@click.command("inspect")
@click.argument("location")
@click.option("--from", "name", default="", help="Name the source instead of recognising it.")
@click.option("--connection", default="")
def inspect_source(location: str, name: str, connection: str) -> None:
    """Branches, files, sizes and warnings of a source. Nothing is changed."""
    from av_integrations import adapters
    from av_integrations.migration import engine
    from av_integrations.migration import plan as plans

    def look():
        used, where = name, location
        if not used:
            used, detected = adapters.detect(location)
            where = detected.location
        source = engine.open_source(used, where, connection)
        try:
            return source.inspect(where, plans.scope(plans.options()))
        finally:
            source.close()

    seen = _call("inspect", look)
    data = seen.to_json()
    text = [f"{seen.platform} at {seen.location}",
            f"  {seen.revisions} revisions, {seen.files} files, {output.size_text(seen.bytes)}, {seen.runs} runs"]
    if seen.refs:
        text.append("  " + ", ".join(seen.refs[:20]))
    text += [f"  note: {w.message} {w.item}".rstrip() for w in seen.warnings[:30]]
    output.finish("migrate inspect", data, "\n".join(text))


class _PlanGroup(click.Group):
    """`av migrate plan SOURCE` as well as `plan show` and `plan validate`."""

    accepts_shorthand = True

    def resolve_command(self, ctx, args):
        if args and args[0] not in self.commands:
            args = ["make", *args]
        return super().resolve_command(ctx, args)


@click.group("plan", cls=_PlanGroup)
def plan_group() -> None:
    """Make a plan from a source, show one, or check a plan file."""


@plan_group.command("make", hidden=True)
@click.argument("location")
@click.option("--from", "name", default="", help="Name the source instead of recognising it.")
@click.option("-o", "--out", type=click.Path(dir_okay=False), help="Write the plan to this file.")
@plan_options
def plan_make(location: str, name: str, out: str | None, **found: Any) -> None:
    from av_integrations.migration import engine

    plan = _call("plan", lambda: engine.make_plan(location, name, _options(found)))
    if out:
        _call("plan", lambda: Path(out).write_text(json.dumps(plan, indent=1, sort_keys=True) + "\n",
                                                   encoding="utf-8"))
    output.finish("migrate plan", plan, _describe(plan) + (f"\n  written to {out}" if out else ""))


def _read_plan(command: str, what: str, into: str | None) -> dict:
    """A plan file, or the id of a migration in this repository."""
    from av_integrations.migration import plan as plans
    from av_integrations.migration.state import State

    def read():
        if Path(what).is_file():
            found = json.loads(Path(what).read_text(encoding="utf-8-sig"))
        else:
            found = State(_target(into), what).plan()
        plans.validate(found)
        return found

    return _call(command, read)


@plan_group.command("show")
@click.argument("what", metavar="ID_OR_FILE")
@click.option("--into", type=click.Path(file_okay=False))
@click.option("--tree", "views", flag_value="tree", multiple=True, help="The folders each branch and tag will hold.")
@click.option("--graph", "views", flag_value="graph", multiple=True, help="The history, and what the project holds and needs, as Mermaid graphs.")
@click.option("--conflicts", "views", flag_value="conflicts", multiple=True, help="Names that cannot arrive as they are.")
@click.option("--impact", "views", flag_value="impact", multiple=True, help="Files that still name the old tool.")
def plan_show(what: str, into: str | None, views: tuple[str, ...]) -> None:
    """Show a plan."""
    from av_integrations.migration import explain

    plan = _read_plan("plan show", what, into)
    found: dict[str, Any] = {}
    text = [_describe(plan)]
    here = _target(into, plan["source"]["location"])
    for view in views:
        if view == "tree":
            found[view] = _call("plan show", lambda: explain.tree(plan))
            for ref, names in found[view].items():
                text += [f"{ref}:"] + [f"  {name}" + (f" ({count} files)" if name.endswith("/") else "")
                                       for name, count in names.items()]
        elif view == "graph":
            found[view] = _call("plan show", lambda: explain.graph(plan))
            found["dependencies"] = _call("plan show", lambda: explain.dependencies(plan))
            text += [found[view].rstrip(), found["dependencies"]["mermaid"].rstrip()]
        elif view == "conflicts":
            found[view] = _call("plan show", lambda: explain.conflicts(here, plan))
            text += [f"{c['kind']}: {c['name']} - {c['reason']}" for c in found[view]] or ["no conflicts"]
        else:
            found[view] = _call("plan show", lambda: explain.impact(here))
            text += [f"{f['file']}: line {', '.join(map(str, f['lines']))}" for f in found[view]] or [
                "no file here names an old tool"]
    output.finish("migrate plan show", {**plan, **found}, "\n".join(text))


@plan_group.command("validate")
@click.argument("file", type=click.Path(exists=True, dir_okay=False))
def plan_validate(file: str) -> None:
    """Check that a plan file is complete and was not edited."""
    plan = _read_plan("plan validate", file, None)
    output.finish("migrate plan validate", {"valid": True, "id": plan["id"]}, f"{plan['id']} is valid")


def _unfinished(command: str, root: Path) -> str:
    from av_integrations.migration import engine

    open_ones = [m["id"] for m in _call(command, lambda: engine.history(root))
                 if m["state"] not in ("finalised", "rolled_back", "cancelled")]
    if len(open_ones) != 1:
        fail(None, "validation", "name the migration: " + (", ".join(open_ones) or "none is unfinished here"),
             command=f"migrate {command}")
    return open_ones[0]


@click.command("run")
@click.argument("what", metavar="[PLAN_OR_ID]", required=False)
@run_options
def run_plan(what: str | None, **found: Any) -> None:
    """Run a plan file, or continue a migration."""
    from av_integrations.migration import engine

    if what and Path(what).is_file():
        plan = _read_plan("run", what, None)
        root = _target(found["into"], plan["source"]["location"])
        if found["dry_run"]:
            output.finish("migrate run", {"plan": plan, "into": str(root)}, _describe(plan) + f"\n  into {root}")
            return
        if not found["yes"]:
            if _json() or not _at_terminal():
                fail(None, "validation", "approve the plan with --yes", command="migrate run")
            click.echo(_describe(plan))
            if not click.confirm(f"Import into {root}?", default=False):
                click.echo("Nothing was changed.")
                return
        _call("run", lambda: engine.prepare(root, plan))
        migration_id = plan["id"]
    else:
        root = _repo("run", found["into"])
        migration_id = what or _unfinished("run", root)
        if found["dry_run"]:
            plan = _read_plan("run", migration_id, str(root))
            output.finish("migrate run", {"plan": plan, "into": str(root)}, _describe(plan))
            return
    _execute("run", root, migration_id, **{k: found[k] for k in
             ("on_secret", "accept_failed", "workers", "rate", "push_after", "show_progress", "if_source_changed",
              "preview")})


@click.command("resume")
@click.argument("migration_id", required=False)
@run_options
def resume(migration_id: str | None, **found: Any) -> None:
    """Continue a paused or incomplete migration."""
    from av_integrations.migration import explain
    from av_integrations.migration.state import State

    root = _repo("resume", found["into"])
    identifier = migration_id or _unfinished("resume", root)
    if not _json():
        for step in _call("resume", lambda: explain.pending(State(root, identifier))):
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
    from av_integrations.migration import engine

    result = _call("hydrate", lambda: engine.hydrate(_repo("hydrate", into), path))
    if result["problems"]:
        first = result["problems"][0]
        fail(None, "migration_incomplete", f"{len(result['problems'])} not fetched; {first['item']}: {first['reason']}",
             command="migrate hydrate", data=result)
    text = "\n".join(result["fetched"]) or "Nothing to fetch in the working tree; `av checkout` the branch first."
    output.finish("migrate hydrate", result, text)


@click.command("status")
@click.argument("migration_id", required=False)
@_into
def status(migration_id: str | None, into: str | None) -> None:
    """Where the migrations of this repository stand."""
    from av_integrations.migration import engine

    root = _repo("status", into)
    rows = [m for m in _call("status", lambda: engine.history(root)) if not migration_id or m["id"] == migration_id]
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
    from av_integrations.migration import engine
    from av_integrations.migration.state import State

    root = _repo("history", into)
    if migration_id:
        rounds = _call("history", lambda: State(root, migration_id).get("rounds", []))
        output.finish("migrate history", {"migration": migration_id, "rounds": rounds}, "\n".join(map(_round_text, rounds)) or "No sync yet; `av migrate sync` does one.")
        return
    rows = _call("history", lambda: engine.history(root))
    text = "\n".join(f"{m['id']}  {m['state']:<11} {m['revisions']} revisions, {output.size_text(m['bytes'])}  "
                     f"{m['source']['location']}" for m in rows)
    output.finish("migrate history", {"migrations": rows}, text or "No migration here yet.")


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
    from av_integrations.migration import sync as syncing

    root = _repo("sync", into)
    while True:
        result = _call("sync", lambda: syncing.sync(root, migration_id, two_way=two_way, policy=conflicts,
                                                     on_secret=on_secret or ""))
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
    from av_integrations.migration import sync as syncing

    result = _call("cutover", lambda: syncing.cutover(_repo("cutover", into), migration_id,
                                                  on_secret=on_secret or ""))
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
    from av_integrations.migration import engine

    _call("pause", lambda: engine.pause(_repo("pause", into), migration_id))
    output.finish("migrate pause", {"id": migration_id}, f"{migration_id} will pause.")


@click.command("cancel")
@click.argument("migration_id")
@_into
def cancel(migration_id: str, into: str | None) -> None:
    """Give up an unfinished migration and remove what it added."""
    from av_integrations.migration import engine

    _call("cancel", lambda: engine.cancel(_repo("cancel", into), migration_id))
    output.finish("migrate cancel", {"id": migration_id}, f"{migration_id} was removed; `av gc --local` frees the space.")


@click.command("rollback")
@click.argument("migration_id")
@click.option("--yes", "-y", is_flag=True)
@_into
def rollback(migration_id: str, yes: bool, into: str | None) -> None:
    """Take a finished migration back: branches and tags return, its commits are removed."""
    from av_integrations.migration import engine

    root = _repo("rollback", into)
    if not yes and (_json() or not _at_terminal()
                    or not click.confirm(f"Remove the commits of {migration_id} from {root}?", default=False)):
        fail(None, "validation", "confirm with --yes", command="migrate rollback")
    report = _call("rollback", lambda: engine.rollback(root, migration_id))
    output.finish("migrate rollback", report, f"{migration_id} was rolled back; `av gc --local` frees the space.")


@click.command("report")
@click.argument("migration_id")
@click.option("--format", "form", type=click.Choice(["md", "json", "html"]), default="md")
@click.option("--explain", "path", help="Why this file was copied, changed, left out or referenced.")
@click.option("--compare", "side_by_side", is_flag=True, help="The source and the result side by side.")
@_into
def report_command(migration_id: str, form: str, path: str | None, side_by_side: bool, into: str | None) -> None:
    """The report of a migration."""
    from av_integrations.migration import explain
    from av_integrations.migration import report as reports
    from av_integrations.migration.state import State

    root = _repo("report", into)
    if path:
        history = _call("report", lambda: explain.why(State(root, migration_id), path))
        output.finish("migrate report", {"path": path, "history": history}, "\n".join(
            f"{h['revision'][:12]}: {h['state']} - {h['reason']} (transferred {'yes' if h['transferred'] else 'no'}, "
            f"verified {'yes' if h['verified'] else 'no'})" for h in history))
        return
    if side_by_side:
        sides = _call("report", lambda: explain.compare(State(root, migration_id)))
        lines = [f"{name:10} source {sides[name]['source']:>10}  result {sides[name]['result']:>10}"
                 for name in ("files", "revisions", "refs", "bytes")]
        lines += [f"renamed: {name} -> {ref}" for name, ref in sides["renamed"].items()]
        lines += [f"not copied: {name}" for name in sides["not_copied"][:200]]
        output.finish("migrate report", sides, "\n".join(lines))
        return
    built = _call("report", lambda: reports.build(State(root, migration_id)))
    if _json() or form == "json":
        output.finish("migrate report", built, json.dumps(built, indent=1, sort_keys=True))
    else:
        click.echo(reports.html(built) if form == "html" else reports.markdown(built), nl=False)
