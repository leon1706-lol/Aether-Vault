"""`av_cli.output`: the JSON envelope or the text, and one way to write a size."""
from __future__ import annotations

import json

import pytest

from av_cli import output
from av_core import outputmode


def test_text_mode_prints_the_text_and_lets_the_command_go_on(monkeypatch, capsys):
    monkeypatch.setattr(outputmode, "current_output_mode", lambda: "text")
    assert output.finish("trash list", {"a": 1}) is False
    assert capsys.readouterr().out == ""
    assert output.finish("trash list", {"a": 1}, "Done.", fg="green") is False
    assert capsys.readouterr().out == "Done.\n"


def test_json_mode_prints_one_envelope_and_nothing_else(monkeypatch, capsys):
    monkeypatch.setattr(outputmode, "current_output_mode", lambda: "json")
    assert output.finish("trash list", {"a": 1}, "Done.") is True
    envelope = json.loads(capsys.readouterr().out)
    assert (envelope["ok"], envelope["data"], envelope["meta"]["command"]) == (True, {"a": 1}, "trash list")


@pytest.mark.parametrize("count, text", [
    (0, "0 B"), (1023, "1023 B"), (1024, "1.0 KB"), (3 * 1024**2, "3.0 MB"), (3 * 1024**3 // 2, "1.5 GB"),
    (5 * 1024**4, "5.0 TB"), (5 * 1024**5, "5120.0 TB"),
])
def test_a_size_is_written_in_its_largest_unit(count, text):
    assert output.size_text(count) == text
