"""What the commands of `av migrate` share: how they ask, where they work and how a plan reads."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import click

from av_cli import frame, output
from av_cli.core import current_output_mode, fail
from av_engine.repo import find_repo_root

from .. import area, contracts


def _json() -> bool:
    return current_output_mode() == "json"


def _at_terminal() -> bool:
    from av_cli import ui

    return ui.can_ask()


def _run(command: str, operation, request, **hooks):
    return frame.run(operation, request, command=f"migrate {command}", **hooks)


def _target(into: str | None, location: str = "") -> Path:
    """`--into`, else the repository we are in, else the folder being moved, else here."""
    if into:
        return Path(into).resolve()
    found = find_repo_root()
    if found:
        return found
    return Path(location).resolve() if location and Path(location).is_dir() else Path.cwd()


def _repo(command: str, into: str | None) -> str:
    root = _target(into)
    if not (root / ".av").is_dir():
        fail(None, "not_a_repo", f"{root} is not an Aether-Vault repository", command=f"migrate {command}")
    return str(root)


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


def _options(found: dict[str, Any]) -> dict[str, Any]:
    return _run("plan", area.PLAN_OPTIONS, contracts.PlanOptions(found))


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


def _read_plan(command: str, what: str, into: str | None) -> dict:
    """A plan file, or the id of a migration in this repository."""
    return _run(command, area.READ_PLAN, contracts.ReadPlan(what, str(_target(into))))
