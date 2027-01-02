"""Addresses, the benchmark, serving models and metrics."""
import os
from pathlib import Path

import click

from av_cli import driver_frame as host
from av_cli.core import current_output_mode, fail

from .group import driver


def _address_options(command):
    command = click.option("--require-pinned", is_flag=True, help="Refuse addresses that can move (branches and tags).")(command)
    command = click.option("--ref", help="For a digest in a registry project: the version to look in (default main).")(command)
    return click.option("--repo", help="The repository to use: a folder or remote://NAME (default: this folder's, else origin).")(command)


def _opened(url: str, repo: str | None, ref: str | None, require_pinned: bool):
    return host.guard(lambda: host.require_driver().open_address(url, repo, ref, require_pinned))


@driver.command("benchmark")
@click.option("--quick", is_flag=True, help="A small data set and 3 runs: a check, not a result to publish.")
@click.option("--runs", type=click.IntRange(min=1), default=None, help="Runs per measurement (default 10, quick 3).")
@click.option("--plan-data", is_flag=True, help="The large data set: about 30 GiB of free disk and hours of time.")
@click.option("--save-json", "save_json", type=click.Path(dir_okay=False), default=None, help="Keep every raw value in this file.")
@click.option("--markdown", "markdown_path", type=click.Path(dir_okay=False), default=None, help="Write the tables to this file.")
@click.option("--budgets", type=click.Path(exists=True, dir_okay=False), default=None, help="Fail when a budget of this file is missed.")
def driver_benchmark(quick: bool, runs: int | None, plan_data: bool, save_json: str | None, markdown_path: str | None, budgets: str | None) -> None:
    """Read the same data five ways: local files, SDK, full download, mount with an empty and with a warm cache.

    Uses a scratch repository and a Driver folder of its own; your cache and mounts are not touched."""
    import json

    host.require_driver()
    from av_driver.bench import report, run

    say = (lambda _text: None) if current_output_mode() == "json" else click.echo
    result = host.guard(lambda: run.benchmark(quick, runs, say, plan_data))
    table = report.markdown(result)
    for path, text in ((save_json, json.dumps(result, indent=2, sort_keys=True) + "\n"), (markdown_path, table)):
        if path:
            with open(path, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
    wrong = []
    if budgets:
        with open(budgets, encoding="utf-8") as handle:
            wrong = report.over_budget(result, json.load(handle)["budgets"])
    if wrong:
        fail(None, "validation", "over budget: " + "; ".join(wrong))
    host.show(result, "driver benchmark", table.splitlines())


@driver.command("resolve")
@click.argument("url")
@_address_options
def driver_resolve(url: str, repo: str | None, ref: str | None, require_pinned: bool) -> None:
    """Say what an av:// address names, pinned to its commit. Downloads no file content."""
    with _opened(url, repo, ref, require_pinned) as opened:
        data = host.guard(opened.to_dict)
    host.show(data, "driver resolve", [data["address"], f"{data['kind']}, {data['files']} file(s), {data['size']} bytes"])


@driver.command("open")
@click.argument("url")
@click.option("-o", "--output", "target", type=click.Path(dir_okay=False), help="Write to this file instead of the standard output.")
@_address_options
def driver_open(url: str, target: str | None, repo: str | None, ref: str | None, require_pinned: bool) -> None:
    """Fetch the file (or tensor) an av:// address names, verified, without a mount."""
    if target is None and current_output_mode() == "json":
        fail(None, "validation", "with --output json the content needs a file: add -o FILE")
    with _opened(url, repo, ref, require_pinned) as opened:
        if target is None:
            out = click.get_binary_stream("stdout")
            content = host.guard(opened.read) if opened.address.tensor or opened.entry is None else None
            for block in [content] if content is not None else opened.version.blocks(opened.entry):
                out.write(block)
            return
        written = host.guard(lambda: opened.save(Path(target)))
        data = {**host.guard(opened.to_dict), "output": os.path.abspath(target), "written": written}
    host.show(data, "driver open", [f"{data['address']} -> {target} ({written} bytes)"])


@driver.group("model")
def driver_model() -> None:
    """Models that running programs keep on the graphics card (sessions opened with a name)."""


def _control():
    host.require_driver()
    from av_driver.accel import control

    return control


@driver_model.command("list")
def driver_model_list() -> None:
    """List the named model sessions of this user."""
    rows = host.guard(_control().sessions)
    host.show({"sessions": rows}, "driver model list",
          [f"{r['name']:<20} {r['ref'][:12]:<12} {r['device']:<8} {r.get('path', '')} (pid {r['pid']})" for r in rows]
          or ["No program holds a named model."])


@driver_model.command("switch")
@click.argument("session")
@click.option("--ref", required=True, help="The version to switch to: a branch, tag or commit.")
def driver_model_switch(session: str, ref: str) -> None:
    """Switch SESSION to another version; only the tensors that differ are loaded."""
    data = host.guard(lambda: _control().ask(session, {"do": "switch", "ref": ref}))
    host.show(data, "driver model switch",
          [f"{session}: {data['loaded']} tensors loaded, {data['kept']} kept, {data['seconds'] * 1000:.0f} ms"])


@driver_model.command("release")
@click.argument("session")
def driver_model_release(session: str) -> None:
    """Free the graphics memory of SESSION; the program must switch again before it uses the model."""
    data = host.guard(lambda: _control().ask(session, {"do": "release"}))
    host.show(data, "driver model release", [f"{session}: the graphics memory is free."])


@driver.command("metrics")
@click.option("--listen", metavar="HOST:PORT", help="Serve /metrics there, for example 127.0.0.1:9477. Another host needs the token shown.")
@click.option("--off", is_flag=True, help="Stop serving metrics.")
def driver_metrics(listen, off) -> None:
    """Numbers for operators in Prometheus form. Off unless you switch them on."""
    if listen and off:
        fail(None, "validation", "--listen and --off exclude each other")
    api = host.require_driver()
    data = host.guard(lambda: api.metrics(listen, off))
    if not data["enabled"]:
        lines = ["Metrics are off. Switch them on with: av driver metrics --listen 127.0.0.1:9477"]
    else:
        lines = [f"Metrics are served on http://{data['listen']}/metrics while the Driver runs."]
    if data["token"]:
        lines += ["Token, shown only now (send it as 'Authorization: Bearer TOKEN'):", data["token"]]
    if data["text"]:
        lines += ["", data["text"].rstrip()]
    host.show(data, "driver metrics", lines)
