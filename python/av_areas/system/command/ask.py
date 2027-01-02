"""av ask — questions about this repository's history, with the user's own model."""
from __future__ import annotations

import click

from av_cli import frame, output
from av_cli.core import ensure_repo, fail

from .. import area, contracts
from ..service.ask import destination


def _on(config: dict) -> str:
    return f"On: {config['model']} at {destination(config)}."


def _done(data: dict, text: str) -> None:
    if not output.finish("ask", data):
        click.echo(text)


@click.command(name="ask")
@click.argument("question", required=False)
@click.option("--setup", "provider", type=click.Choice(["claude", "local"]), help="Turn it on and pick the model.")
@click.option("--model", help="With --setup: the model name.")
@click.option("--url", help="With --setup local: the model server, e.g. http://localhost:11434/v1.")
@click.option("--off", "turn_off", is_flag=True, help="Turn it off again.")
@click.option("--show", is_flag=True, help="Print exactly what would be sent and send nothing.")
@click.option("--yes", "-y", is_flag=True, help="Send without asking first.")
@click.option("--limit", default=200, show_default=True, type=click.IntRange(1, 5000), help="Newest commits to include.")
def ask_command(question, provider, model, url, turn_off, show, yes, limit) -> None:
    """Ask about your history: "av ask 'why did val_loss jump?'". Off until set up. Never sends files."""

    def run(operation, request, **hooks):
        return frame.run(operation, request, command="ask", repo=ensure_repo, **hooks)

    if provider:
        config = run(area.ASK_SETUP, contracts.AskSetup(provider, model, url))
        return _done(config, _on(config))
    if turn_off:
        return _done(run(area.ASK_OFF, contracts.Nothing()), "Off.")
    if not question:
        data = run(area.ASK_STATUS, contracts.Nothing())
        return _done(data, _on(data) if data["provider"] else
                     "Off. Turn it on with `av ask --setup claude` or `--setup local --url ... --model ...`.")
    request = contracts.AskQuestion(question, limit)
    summary: list[str] = []
    if show:
        data = run(area.ASK_PREVIEW, request, summary=summary.append)
        return _done(data, f"{summary[0]}.\n\n{data['system']}\n\n{data['prompt']}")

    def confirm(text: str) -> None:
        if yes:
            return
        if output.machine_readable():
            fail(None, "validation", f"{text}. Confirm with --yes.", command="ask")
        click.confirm(f"{text}. Send?", abort=True)

    result = run(area.ASK, request, confirm=confirm)
    cited = "\nCommits: " + ", ".join(h[:10] for h in result["commits"]) if result["commits"] else ""
    warning = ("\nWARNING: not found in this repository: " + ", ".join(result["unverified"])
               if result["unverified"] else "")
    _done(result, result["answer"] + cited + warning)
