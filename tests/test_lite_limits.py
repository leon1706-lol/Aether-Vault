"""`scripts/lite_limits.py` compares AV Lite with v1.16.0; CI runs it whole, here each part on stand-ins."""
from __future__ import annotations

import os
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import lite_limits  # noqa: E402

HELP = """Usage: av [OPTIONS] COMMAND [ARGS]...

Options:
  --help  Show this message and exit.

Commands:
  add     Stage files.
  status  What changed
          over two lines.

  2 more commands in AV Main: av capabilities
"""


def _side(**changed) -> dict:
    return {"size": 1000, "requires": ["click"], "commands": ["add"], "times": {"status": 0.1}, **changed}


def test_the_same_numbers_hold_every_limit():
    assert lite_limits.judge(_side(), _side(size=1100, times={"status": 0.103}, commands=[])) == []


@pytest.mark.parametrize("changed, says", [
    ({"size": 1101}, "the wheel grew by 10.1%"),
    ({"requires": ["click", "numpy"]}, "the required packages changed"),
    ({"commands": ["add", "workflow"]}, "lists new commands: workflow"),
    ({"times": {"status": 0.104}}, "av status starts 4.0% slower"),
])
def test_each_limit_is_named(changed, says):
    (problem,) = lite_limits.judge(_side(), _side(**changed))
    assert says in problem


def test_the_commands_of_a_help_text():
    assert lite_limits.commands_in(HELP) == ["2", "add", "status"]


def test_only_what_is_always_needed_counts(tmp_path):
    wheel = tmp_path / "x.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr("x-1.dist-info/METADATA", "Name: x\r\nRequires-Dist: rich\r\nRequires-Dist: click\r\n"
                                                   "Requires-Dist: numpy; extra == 'sci'\r\n\r\nRequires-Dist: in the text\r\n")
    assert lite_limits.requires_of(wheel) == ["click", "rich"]


def test_a_failed_command_ends_with_its_output(tmp_path):
    assert lite_limits.run([sys.executable, "-c", "print(1)"], tmp_path, dict(os.environ)) == "1\n"
    with pytest.raises(SystemExit, match="failed .3."):
        lite_limits.run([sys.executable, "-c", "raise SystemExit(3)"], tmp_path, dict(os.environ))


def test_the_sides_are_timed_in_turns_and_the_warm_up_does_not_count(monkeypatch):
    calls, ticks = [], iter([0, 0, 10, 12, 20, 25, 30, 31, 40, 44])
    monkeypatch.setattr(lite_limits, "run", lambda command, cwd, env: calls.append(command[0]))
    sides = {"old": {"av": "a", "work": Path()}, "new": {"av": "b", "work": Path()}}
    assert lite_limits.fastest(sides, ("status",), 2, {}, clock=lambda: next(ticks)) == {"old": 1, "new": 4}
    assert calls == ["a", "b"] * 3


def test_a_source_tree_comes_out_of_git(tmp_path):
    assert (lite_limits.source_of("HEAD", tmp_path / "source") / "setup.py").is_file()


def test_wheels_install_and_prepare_run_what_they_should(tmp_path, monkeypatch):
    calls = []

    def run(command, cwd, env):
        command = [str(part) for part in command]
        calls.append(command)
        if "build" in command:
            out = Path(command[command.index("--outdir") + 1])
            out.mkdir(exist_ok=True)
            name = "aether_vault_plugin_sdk" if command[-1].endswith("plugin-sdk") else "aether_vault_lite"
            (out / f"{name}-1-py3-none-any.whl").write_bytes(b"")
            assert env["SETUPTOOLS_SCM_PRETEND_VERSION"] == "1.0"
        if "-c" in command:
            (tmp_path / "site").mkdir(exist_ok=True)
            return f"{tmp_path / 'site'}\n"
        return ""

    monkeypatch.setattr(lite_limits, "run", run)
    builder = lite_limits.environment(tmp_path / "builder", {})
    assert builder.parent.parent == tmp_path / "builder"
    lite, sdk = lite_limits.wheels(builder, tmp_path / "source", "1.0", tmp_path / "out", {})
    assert all(command[0] == str(builder) for command in calls if "build" in command)
    assert (lite.name, sdk.name) == ("aether_vault_lite-1-py3-none-any.whl", "aether_vault_plugin_sdk-1-py3-none-any.whl")

    av = lite_limits.install(lite, sdk, tmp_path / "env", {})
    assert av.parent.parent == tmp_path / "env" and (tmp_path / "site" / "installed-here.pth").read_text().strip()

    lite_limits.prepare(av, tmp_path / "repo", {})
    assert len(list((tmp_path / "repo").glob("f*.txt"))) == 200
    assert calls[-1][1:] == ["commit", "-m", "first", "--no-upload"]


@pytest.mark.parametrize("slower, code", [(1.0, 0), (2.0, 1)])
def test_the_whole_comparison(tmp_path, monkeypatch, capsys, slower, code):
    timed = []

    def wheels(builder, source, version, out, env):
        out.mkdir()
        (out / "lite.whl").write_bytes(b"x" * 100)
        return out / "lite.whl", out / "sdk.whl"

    def fastest(sides, args, rounds, env):
        timed.append(rounds)
        return {"old": 0.1, "new": 0.1 * slower}

    monkeypatch.setattr(lite_limits, "environment", lambda where, env: where / "python")
    monkeypatch.setattr(lite_limits, "source_of", lambda ref, into: into)
    monkeypatch.setattr(lite_limits, "wheels", wheels)
    monkeypatch.setattr(lite_limits, "install", lambda lite, sdk, where, env: where / "av")
    monkeypatch.setattr(lite_limits, "prepare", lambda av, work, env: None)
    monkeypatch.setattr(lite_limits, "requires_of", lambda wheel: ["click"])
    monkeypatch.setattr(lite_limits, "run", lambda command, cwd, env: HELP)
    monkeypatch.setattr(lite_limits, "fastest", fastest)

    assert lite_limits.main(["--work", str(tmp_path), "--rounds", "2"]) == code
    said = capsys.readouterr().out
    assert "wheel: 100 -> 100 bytes" in said and ("limit: av status" in said) == bool(code)
    assert set(timed) == ({2, 8} if code else {2})  # a slow result is measured again, longer
