"""`av migrate` before anything moves: sources, discover, scan, inspect, plans and what the project needs afterwards."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import click

from av_cli import output
from av_cli.core import fail

from .. import area, contracts
from .migrate_common import _at_terminal, _describe, _json, _options, _read_plan, _repo, _run, _target, plan_options


@click.command("sources")
def sources() -> None:
    """Every source `av migrate` can read."""
    listed = _run("sources", area.LIST_SOURCES, contracts.Nothing())
    output.finish("migrate sources", listed, "\n".join(f"{r['name']:<14} {r['about']}" for r in listed["sources"]))


@click.command("discover")
@click.argument("path", default=".", type=click.Path(exists=True, file_okay=False))
def discover_local(path: str) -> None:
    """Which tools' data is in PATH and the folders right below it. Nothing is changed."""
    found = _run("discover", area.DISCOVER_FOLDER, contracts.DiscoverFolder(path))
    text = "\n".join(f"{r['source']:<14} {r['path']}" for r in found["found"]) or "No other tool's data found; " \
        "`av migrate PATH` takes a plain folder too."
    output.finish("migrate discover", found, text)


@click.command("scan")
@click.argument("folders", nargs=-1, type=click.Path(exists=True, file_okay=False))
@click.option("--only", is_flag=True, help="Look only in the folders named, not in the tools' usual places.")
def scan_computer(folders: tuple[str, ...], only: bool) -> None:
    """Everything on this computer that could move: each tool's usual place, and FOLDERS. Nothing is changed."""
    found = _run("scan", area.SCAN_COMPUTER, contracts.ScanComputer(folders, only))
    rows = found["found"]
    lines = [f"{output.size_text(r['bytes']):>10}{'+' if r['at_least'] else ' '} {r['source']:<13}{'in AV ' if r['in_av'] else ''}"
             f"{r['path']}\n{'':>26}{r['command']}" for r in rows]
    output.finish("migrate scan", found, "\n".join(lines) or "Nothing found. `av migrate scan FOLDER` looks in your own folders.")


@click.command("suggest")
@click.argument("migration_id")
@click.option("--into", type=click.Path(file_okay=False), help="Project folder.")
@click.option("--apply", "apply_it", is_flag=True, help="Make the changes, as one commit.")
@click.option("--yes", "-y", is_flag=True, help="With --apply: do not ask.")
def suggest_setup(migration_id: str, into: str | None, apply_it: bool, yes: bool) -> None:
    """Write av-setup.patch: what a moved project's scripts, CI and workflow files need. Changes nothing by itself."""
    root = _repo("suggest", into)
    request = contracts.Suggest(root, migration_id)
    made = _run("suggest", area.SUGGEST_SETUP, request)
    data, patch = made["data"], made["diff"]
    notes = "\n".join(f"  not changed: {note}" for note in data["notes"])
    text = f"{patch}\n{notes}".strip() or "Nothing to change."
    if apply_it and patch:
        if not yes:
            if _json() or not _at_terminal():
                fail(None, "validation", "approve the changes with --apply --yes", command="migrate suggest")
            click.echo(text)
            if not click.confirm("Make these changes as one commit?", default=False):
                click.echo("Nothing was changed.")
                return
        data["commit"] = _run("suggest", area.APPLY_SUGGESTIONS, request, found=made["found"])["commit"]
        text = f"{len(data['files'])} file(s) changed in commit {data['commit'][:12]}; `av revert` undoes it."
    elif patch:
        text += f"\n\nWritten to {Path(root) / data['patch']}. `--apply` makes the changes."
    output.finish("migrate suggest", data, text)


@click.command("inspect")
@click.argument("location")
@click.option("--from", "name", default="", help="Name the source instead of recognising it.")
@click.option("--connection", default="")
def inspect_source(location: str, name: str, connection: str) -> None:
    """Branches, files, sizes and warnings of a source. Nothing is changed."""
    looked = _run("inspect", area.INSPECT_SOURCE, contracts.InspectSource(location, name, connection))
    seen, data = looked["seen"], looked["data"]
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
    plan = _run("plan", area.MAKE_PLAN, contracts.MakePlan(location, name, _options(found)))
    if out:
        _run("plan", area.WRITE_PLAN, contracts.PreparedPlan(out, plan))
    output.finish("migrate plan", plan, _describe(plan) + (f"\n  written to {out}" if out else ""))


@plan_group.command("show")
@click.argument("what", metavar="ID_OR_FILE")
@click.option("--into", type=click.Path(file_okay=False))
@click.option("--tree", "views", flag_value="tree", multiple=True, help="The folders each branch and tag will hold.")
@click.option("--graph", "views", flag_value="graph", multiple=True, help="The history, and what the project holds and needs, as Mermaid graphs.")
@click.option("--conflicts", "views", flag_value="conflicts", multiple=True, help="Names that cannot arrive as they are.")
@click.option("--impact", "views", flag_value="impact", multiple=True, help="Files that still name the old tool.")
def plan_show(what: str, into: str | None, views: tuple[str, ...]) -> None:
    """Show a plan."""
    plan = _read_plan("plan show", what, into)
    text = [_describe(plan)]
    here = _target(into, plan["source"]["location"])
    found = _run("plan show", area.PLAN_VIEWS, contracts.PlanViews(str(here), plan, views))
    for view in views:
        if view == "tree":
            for ref, names in found[view].items():
                text += [f"{ref}:"] + [f"  {name}" + (f" ({count} files)" if name.endswith("/") else "")
                                       for name, count in names.items()]
        elif view == "graph":
            text += [found[view].rstrip(), found["dependencies"]["mermaid"].rstrip()]
        elif view == "conflicts":
            text += [f"{c['kind']}: {c['name']} - {c['reason']}" for c in found[view]] or ["no conflicts"]
        else:
            text += [f"{f['file']}: line {', '.join(map(str, f['lines']))}" for f in found[view]] or [
                "no file here names an old tool"]
    output.finish("migrate plan show", {**plan, **found}, "\n".join(text))


@plan_group.command("validate")
@click.argument("file", type=click.Path(exists=True, dir_okay=False))
def plan_validate(file: str) -> None:
    """Check that a plan file is complete and was not edited."""
    plan = _read_plan("plan validate", file, None)
    output.finish("migrate plan validate", {"valid": True, "id": plan["id"]}, f"{plan['id']} is valid")
