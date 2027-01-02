"""ui prompts, repl failure handling and the lowmem runner's waiting, chunking and timeout paths."""
import types
from pathlib import Path

import click
import pytest

from python.av_areas.system.service import lowmem as lowmem_tests
from python.av_cli import repl, ui


class Q:
    """Stand-in for questionary: select()/password() return objects whose ask() yields the scripted answer."""

    def __init__(self, answer):
        self.answer = answer

    def Choice(self, title, value):
        return types.SimpleNamespace(title=title, value=value)

    def select(self, *a, **k):
        return types.SimpleNamespace(ask=lambda: self.answer)

    def password(self, prompt):
        return types.SimpleNamespace(ask=lambda: self.answer)


@pytest.mark.parametrize("answer,expected", [(None, "anonymous"), ("protected", "protected")])
def test_protection_prompt(monkeypatch, answer, expected):
    monkeypatch.setattr(ui, "_questionary", lambda: Q(answer))
    assert ui.select_protection_mode() == expected


@pytest.mark.parametrize("answer,expected", [(None, "generate"), ("existing", "existing")])
def test_token_source_prompt(monkeypatch, answer, expected):
    monkeypatch.setattr(ui, "_questionary", lambda: Q(answer))
    assert ui.select_token_source() == expected


@pytest.mark.parametrize("answer,expected", [("", None), ("tok", "tok")])
def test_existing_token_prompt(monkeypatch, answer, expected):
    monkeypatch.setattr(ui, "_questionary", lambda: Q(answer))
    assert ui.prompt_for_existing_token() == expected


class Session:
    def __init__(self, script):
        self.script = list(script)

    def prompt(self, label):
        item = self.script.pop(0)
        if isinstance(item, BaseException) or (isinstance(item, type) and issubclass(item, BaseException)):
            raise item
        return item


def run(monkeypatch, tmp_path, script, cli_main=None):
    (tmp_path / ".av").mkdir(exist_ok=True)
    monkeypatch.setattr(repl, "PromptSession", lambda *a, **k: Session(script))
    if cli_main:
        from python.av_cli import main

        monkeypatch.setattr(main.cli, "main", cli_main)
    repl.run_repl(tmp_path)


def test_repl_survives_a_failed_session_construction(monkeypatch, tmp_path, capsys):
    (tmp_path / ".av").mkdir()
    monkeypatch.setattr(repl, "PromptSession", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no console")))
    repl.run_repl(tmp_path)
    assert "isn't available" in capsys.readouterr().out


def test_repl_handles_prompt_failures_blank_lines_and_bad_quoting(monkeypatch, tmp_path, capsys):
    run(monkeypatch, tmp_path, [RuntimeError("terminal gone")])
    assert "ended unexpectedly" in capsys.readouterr().out
    run(monkeypatch, tmp_path, ["", "'unterminated", "av", "   ", "exit"])
    assert "Could not parse command" in capsys.readouterr().out


@pytest.mark.parametrize("failure,fragment", [
    (click.ClickException("click failure"), "click failure"),
    (SystemExit(2), ""),
    (RuntimeError("boom"), "boom"),
])
def test_repl_keeps_going_after_command_errors(monkeypatch, tmp_path, capsys, failure, fragment):
    def main(args, prog_name, standalone_mode):
        raise failure

    run(monkeypatch, tmp_path, ["status", "exit"], cli_main=main)
    captured = capsys.readouterr()
    assert fragment in captured.out + captured.err


def test_lowmem_waits_for_free_ram_and_gives_up_after_the_limit(monkeypatch):
    import python.av_engine.sysres as sysres

    readings = iter([10.0, 10.0, 500.0])
    monkeypatch.setattr(sysres, "available_mb", lambda: next(readings))
    monkeypatch.setattr(lowmem_tests.time, "sleep", lambda s: None)
    lines = []
    lowmem_tests._wait_for_free_ram(100, lines.append)
    assert len(lines) == 1 and "waiting for free RAM" in lines[0]
    monkeypatch.setattr(sysres, "available_mb", lambda: 1.0)
    lines.clear()
    lowmem_tests._wait_for_free_ram(100, lines.append, max_wait_s=4.0)
    assert "running anyway" in lines[-1]


def test_lowmem_chunks_by_node_id_and_survives_timeouts(tmp_path, monkeypatch):
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_a.py").write_text("def test_x():\n    pass\n\ndef test_y():\n    pass\n")
    (tmp_path / "pyproject.toml").write_text("[tool.pytest.ini_options]\naddopts = '-p no:randomly'\n")
    import python.av_engine.sysres as sysres

    seen = []

    def fake_collect(test_file, root, k_expr, timeout):
        return ["tests/test_a.py::test_x", "tests/test_a.py::test_y"]

    def fake_measured(args, **kw):
        seen.append(args)
        raise TimeoutError("too slow")

    monkeypatch.setattr(lowmem_tests, "_collect_node_ids", fake_collect)
    monkeypatch.setattr(sysres, "run_measured", fake_measured)
    lines = []
    summary = lowmem_tests.run_lowmem(tests, min_free_mb=0, chunk_size=1, k_expr="x", state_path=tmp_path / "s.json",
                                      echo=lines.append, files=["tests/test_a.py"])
    assert len(seen) == 2 and "-k" not in seen[0]
    assert any("TIMEOUT" in line for line in lines)
    assert summary.files[0].status == "timeout"
    other = tmp_path / "elsewhere" / "test_b.py"
    other.parent.mkdir()
    other.write_text("def test_z():\n    pass\n")
    lowmem_tests.run_lowmem(tests, min_free_mb=0, state_path=tmp_path / "s2.json", echo=lambda m: None,
                            files=[str(other)])
    assert Path(other).exists()
