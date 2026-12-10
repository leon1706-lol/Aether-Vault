"""`av completion` and `av help` (V1.9.0)."""
from __future__ import annotations

import click

from .core import current_output_mode, emit_json, fail


# Asks click's own bash completion machinery (the same `_AV_COMPLETE` protocol) for the candidates.
_POWERSHELL = """Register-ArgumentCompleter -Native -CommandName av -ScriptBlock {
    param($wordToComplete, $commandAst, $cursorPosition)
    $words = $commandAst.ToString()
    $env:COMP_WORDS = $words
    $env:COMP_CWORD = [string]($commandAst.CommandElements.Count - $(if ($wordToComplete) { 1 } else { 0 }))
    $env:_AV_COMPLETE = 'bash_complete'
    $lines = av 2>$null
    Remove-Item Env:COMP_WORDS, Env:COMP_CWORD, Env:_AV_COMPLETE -ErrorAction SilentlyContinue
    foreach ($line in $lines) {
        $kind, $value = $line -split ',', 2
        if ($kind -eq 'plain' -and $value) {
            [System.Management.Automation.CompletionResult]::new($value, $value, 'ParameterValue', $value)
        }
    }
}"""


@click.command("completion")
@click.argument("shell", type=click.Choice(["bash", "zsh", "fish", "powershell"]))
def completion(shell: str) -> None:
    """Print the tab-completion script for SHELL (e.g. `eval "$(av completion bash)"`)."""
    if shell == "powershell":
        script = _POWERSHELL
    else:
        from click.shell_completion import get_completion_class

        root = click.get_current_context().find_root().command
        script = get_completion_class(shell)(root, {}, "av", "_AV_COMPLETE").source()
    if current_output_mode() == "json":
        emit_json(None, "completion", data={"shell": shell, "script": script})
        return
    click.echo(script)


@click.command("help")
@click.argument("command", nargs=-1)
def help_cmd(command: tuple) -> None:
    """Show help for COMMAND (and subcommand), or the command list."""
    ctx = click.get_current_context()
    root = ctx.find_root()
    node, node_ctx = root.command, root
    for name in command:
        if not isinstance(node, click.Group):
            fail(None, "validation", f"'{node.name}' has no subcommand '{name}'.")
        sub = node.get_command(node_ctx, name)
        if sub is None:
            import difflib

            near = difflib.get_close_matches(name, node.list_commands(node_ctx), n=3)
            hint = f" Did you mean: {', '.join(near)}?" if near else ""
            fail(None, "validation", f"No such command: {' '.join(command)}.{hint}")
        node_ctx = click.Context(sub, info_name=name, parent=node_ctx)
        node = sub
    text = node_ctx.get_help()
    if current_output_mode() == "json":
        emit_json(None, "help", data={"command": " ".join(command), "help": text})
        return
    click.echo(text)
