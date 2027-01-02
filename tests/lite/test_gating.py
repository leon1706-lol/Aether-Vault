"""Which commands each edition has, and what a Main-only command says in AV Lite."""
from __future__ import annotations

import click
import pytest

from python.av_engine import editions
from python.av_cli.main import cli


from .conftest import needs_main

def all_commands(monkeypatch) -> dict[str, list[str]]:
    monkeypatch.setenv(editions.ENV_VAR, "main")
    ctx = click.Context(cli)
    found = {}
    for name in cli.list_commands(ctx):
        command = cli.get_command(ctx, name)
        found[name] = sorted(command.list_commands(click.Context(command))) if isinstance(command, click.Group) else []
    return found


@needs_main
def test_every_command_is_classified(monkeypatch):
    registered = set(all_commands(monkeypatch))
    assert not editions.LITE_COMMANDS & editions.MAIN_COMMANDS
    assert registered == editions.LITE_COMMANDS | editions.MAIN_COMMANDS, "add new commands to av_engine/editions.py"


@needs_main
def test_main_subcommands_exist(monkeypatch):
    for path, subcommands in editions.MAIN_SUBCOMMANDS.items():
        group = cli
        for word in path.split():
            group = group.get_command(click.Context(group), word)
        assert subcommands <= set(group.list_commands(click.Context(group))), path


def test_lite_help_lists_only_lite_commands(lite, av):
    listed = cli.list_commands(click.Context(cli))
    assert set(listed) == editions.LITE_COMMANDS
    out = av("--help").output
    assert f"{len(editions.MAIN_COMMANDS)} more commands in AV Main: av capabilities" in out
    assert "sweep" not in out


@needs_main
def test_main_help_has_no_footer(monkeypatch, av):
    monkeypatch.setenv(editions.ENV_VAR, "main")
    assert "more commands in AV Main" not in av("--help").output


@pytest.mark.parametrize("name", sorted(editions.MAIN_COMMANDS))
def test_every_main_command_answers_edition_required(name, lite, av):
    envelope = av.json(name, "anything", "--flag", code=27)
    assert envelope["error"]["code"] == "edition_required"
    assert "av edition --set main" in envelope["error"]["message"]


def test_text_message(lite, av):
    out = av("run", "start", "x", code=27)
    assert "requires AV Main" in out.stderr and "fully compatible" in out.stderr
    assert "requires AV Main" in av("webui", "--help", code=27).stderr


@pytest.mark.parametrize("group,subcommand", [(g, s) for g, subs in sorted(editions.MAIN_SUBCOMMANDS.items()) for s in sorted(subs)])
def test_main_subcommands_of_lite_groups(group, subcommand, lite, av):
    words = group.split()
    assert av.json(*words, subcommand, code=27)["error"]["code"] == "edition_required"
    listed = [line.split()[0] for line in av(*words, "--help").output.split("Commands:")[1].splitlines() if line.strip()]
    assert subcommand not in listed


def test_lite_subcommands_stay(lite, av):
    listed = av("billing", "--help").output
    assert "upgrade" in listed and "storage-limit" in listed


def test_main_only_options(repo, av):
    (repo / "a.txt").write_text("a")
    av("add", ".")
    av("commit", "-m", "one")
    assert av.json("diff", "--content", code=27)["error"]["code"] == "edition_required"
    assert av.json("gc", code=27)["error"]["code"] == "edition_required"
