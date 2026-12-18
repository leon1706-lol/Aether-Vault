"""av ask — questions about this repository's history, with the user's own model."""
from __future__ import annotations

from .core import *  # noqa: F401,F403 -- shared prelude (stdlib + helpers)
from .core import current_output_mode, emit_json, fail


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
    from . import ask

    json_mode = current_output_mode() == "json"

    def done(data: dict, text: str) -> None:
        if json_mode:
            emit_json(None, "ask", data=data)
        else:
            click.echo(text)

    try:
        if provider:
            config = ask.setup(provider, model, url)
            return done(config, f"On: {config['model']} at {ask.destination(config)}.")
        if turn_off:
            ask.turn_off()
            return done({"provider": None}, "Off.")
        config = ask.settings()
        if not question:
            return done({"provider": None, **(config or {})},
                        f"On: {config['model']} at {ask.destination(config)}." if config else
                        "Off. Turn it on with `av ask --setup claude` or `--setup local --url ... --model ...`.")
        if config is None:
            fail(None, "validation", "av ask is off; set it up with `av ask --setup claude|local`.", command="ask")
        repo_root = ensure_repo()
        request = ask.build(repo_root, question, limit)
        summary = (f"{request['commits']} commits and {request['notes']} notes (no files) "
                   f"go to {ask.destination(config)}" +
                   (f"; {request['left_out']} older commits do not fit" if request["left_out"] else ""))
        if show:
            return done({"destination": ask.destination(config), "system": ask.SYSTEM, "prompt": request["prompt"]},
                        f"{summary}.\n\n{ask.SYSTEM}\n\n{request['prompt']}")
        if not yes:
            if json_mode:
                fail(None, "validation", f"{summary}. Confirm with --yes.", command="ask")
            click.confirm(f"{summary}. Send?", abort=True)
        result = ask.ask(repo_root, config, request["prompt"])
    except ask.AskError as exc:
        fail(None, exc.code, str(exc), command="ask")
    cited = "\nCommits: " + ", ".join(h[:10] for h in result["commits"]) if result["commits"] else ""
    warning = ("\nWARNING: not found in this repository: " + ", ".join(result["unverified"])
               if result["unverified"] else "")
    done(result, result["answer"] + cited + warning)
