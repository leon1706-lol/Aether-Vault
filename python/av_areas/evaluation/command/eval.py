"""av eval — task/eval registry, integrity locks, held-out vault, blind scoring, external
adapters (v1.3.1). A suite definition is a CAS object (`casobj.py`); `POST /api/eval/results`
requires the `scorer` scope server-side, which is the held-out vault's actual enforcement,
not just convention. Blind suites create results with `revealed=False` until `av eval reveal`.
"""
import json

import click

from av_cli import frame, output
from av_cli.core import ensure_repo

from .. import area, contracts


def _run(operation, request):
    return frame.run(operation, request, repo=ensure_repo)


@click.group("eval")
def eval_group() -> None:
    """Task/eval registry: frozen suites, the held-out vault, blind scoring, adapters."""


@eval_group.command("register")
@click.argument("name")
@click.argument("file", type=click.Path(exists=True, dir_okay=False))
@click.option("--blind", is_flag=True, default=False,
              help="Scores against this suite stay hidden from non-scorer readers until revealed.")
def eval_register(name: str, file: str, blind: bool) -> None:
    """Register NAME as an eval suite loaded from FILE."""
    body = _run(area.REGISTER_SUITE, contracts.RegisterSuite(name, file, blind))
    if output.finish("eval register", body):
        return
    click.secho(f"Eval suite '{name}' registered ({body['id'][:8]})"
               + (", blind" if blind else ""), fg="green")


@eval_group.command("list")
@click.option("--project", "project_id", default=None)
def eval_list(project_id: str | None) -> None:
    found = _run(area.LIST_SUITES, contracts.InProject(project_id))
    if output.finish("eval list", found):
        return
    for r in found["suites"]:
        flags = " ".join(f for f, v in (("frozen", r["frozen"]), ("blind", r["blind"])) if v)
        click.echo(f"  {r['id'][:8]}  {r.get('name') or '-':<20} {flags}")


@eval_group.command("show")
@click.argument("suite_id")
def eval_show(suite_id: str) -> None:
    row = _run(area.SHOW_SUITE, contracts.OneSuite(suite_id))
    if output.finish("eval show", row):
        return
    click.secho(f"Eval suite {row['id']}: {row.get('name') or '-'}", bold=True)
    click.echo(f"  frozen: {row['frozen']}   blind: {row['blind']}")


@eval_group.command("freeze")
@click.argument("suite_id")
def eval_freeze(suite_id: str) -> None:
    """Freeze SUITE_ID — no route may mutate it again (todo.md B.7)."""
    answer = _run(area.FREEZE_SUITE, contracts.OneSuite(suite_id))
    if output.finish("eval freeze", answer):
        return
    click.secho(f"Eval suite {suite_id} frozen.", fg="green")


@eval_group.command("score")
@click.argument("suite_id")
@click.option("--run", "run_id", default=None)
@click.option("--metric", "metrics_raw", multiple=True, help="key=value score component.")
def eval_score(suite_id: str, run_id: str | None, metrics_raw: tuple) -> None:
    """Record a score against SUITE_ID — requires the `scorer` scope server-side."""
    from av_cli.core import parse_metric_args

    body = _run(area.SCORE, contracts.ScoreSuite(suite_id, run_id, parse_metric_args(metrics_raw)))
    if output.finish("eval score", body):
        return
    click.secho(f"Score recorded ({body['id']})"
               + (" — hidden until revealed" if not body.get("revealed") else ""), fg="green")


@eval_group.command("results")
@click.option("--suite", "suite_id", default=None)
@click.option("--run", "run_id", default=None)
@click.option("--project", "project_id", default=None)
def eval_results(suite_id: str | None, run_id: str | None, project_id: str | None) -> None:
    found = _run(area.RESULTS, contracts.ListResults(suite_id, run_id, project_id))
    if output.finish("eval results", found):
        return
    for r in found["eval_results"]:
        shown = r["score"] if r["revealed"] else "(hidden)"
        click.echo(f"  #{r['id']}  suite={r['suite_id'][:8]}  score={shown}")


@eval_group.command("reveal")
@click.argument("result_id", type=int)
def eval_reveal(result_id: int) -> None:
    answer = _run(area.REVEAL, contracts.OneResult(result_id))
    if output.finish("eval reveal", answer):
        return
    click.secho(f"Result #{result_id} revealed: {answer['score']}", fg="green")


@eval_group.group("adapter")
def eval_adapter() -> None:
    """External eval adapters: subprocess contract, JSON stdin -> JSON stdout."""


@eval_adapter.command("add")
@click.argument("name")
@click.option("--command", "command_str", required=True,
              help="Shell-quoted command, e.g. --command \"python score.py\".")
def adapter_add(name: str, command_str: str) -> None:
    import shlex

    answer = _run(area.ADD_ADAPTER, contracts.AddAdapter(name, shlex.split(command_str)))
    if output.finish("eval adapter add", answer):
        return
    click.secho(f"Adapter '{name}' registered.", fg="green")


@eval_adapter.command("list")
@click.option("--project", "project_id", default=None)
def adapter_list(project_id: str | None) -> None:
    found = _run(area.LIST_ADAPTERS, contracts.InProject(project_id))
    if output.finish("eval adapter list", found):
        return
    for r in found["adapters"]:
        click.echo(f"  {r['name']}: {' '.join(r['command'])}")


@eval_adapter.command("run")
@click.argument("name")
@click.option("--input", "input_file", type=click.Path(exists=True, dir_okay=False), default=None,
              help="JSON file piped to the adapter's stdin (default: {}).")
@click.option("--project", "project_id", default=None)
def adapter_run(name: str, input_file: str | None, project_id: str | None) -> None:
    """Run adapter NAME: JSON on stdin, JSON on stdout, non-zero exit = failed scoring —
    success cannot be silently redefined by whatever's currently checked in-tree."""
    answer = _run(area.RUN_ADAPTER, contracts.RunAdapter(name, input_file, project_id))
    if output.finish("eval adapter run", answer):
        return
    click.echo(json.dumps(answer["result"], indent=2))
