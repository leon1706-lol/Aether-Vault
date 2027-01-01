"""`av stats --savings`, and the upgrade tip: rare, and never shown to scripts."""
import json
import sys

import pytest
from click.testing import CliRunner

from av_cli.output import size_text
from python.av_engine import hints
from python.av_areas.runs.service import savings
from python.av_cli.main import cli


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(hints.fsutil, "USER_CONFIG_DIR", tmp_path / "home")
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    for name in (*hints.CI_VARIABLES, "AV_NO_HINTS"):
        monkeypatch.delenv(name, raising=False)
    return tmp_path


def test_savings_are_measured_from_the_commits(home, monkeypatch):
    monkeypatch.chdir(home)
    run = CliRunner().invoke
    assert run(cli, ["init"]).exit_code == 0
    assert savings.measure(home)["saved_percent"] == 0
    (home / "data.txt").write_text("x" * 1000, encoding="utf-8")
    for message in ("one", "two"):
        (home / f"{message}.txt").write_text(message, encoding="utf-8")
        assert run(cli, ["add", "data.txt", f"{message}.txt"]).exit_code == 0
        assert run(cli, ["commit", "-m", message, "--no-upload"]).exit_code == 0
    (home / ".av" / "commits" / "broken.json").write_text("{", encoding="utf-8")
    data = json.loads(run(cli, ["--output", "json", "stats"]).output)["data"]
    assert data["commits"] == 2 and data["full_copy_bytes"] > data["stored_bytes"] and data["saved_bytes"] >= 1000
    text = run(cli, ["stats", "--savings"]).output
    assert "saved" in text and "distinct data" in text
    assert "saved" not in run(cli, ["stats"]).output
    assert size_text(10) == "10 B" and size_text(2560) == "2.5 KB" and size_text(3 * 1024**4) == "3.0 TB"


def test_the_tip_is_rare_and_only_for_people(home, monkeypatch, capsys):
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True, raising=False)
    assert hints.show("storage_full", now=1e9) is True
    assert "Tip:" in capsys.readouterr().err
    assert hints.show("storage_full", now=1e9 + 3600) is False  # once a week
    assert hints.show("trial_ended", now=1e9 + hints.WEEK + 1) is True
    assert hints.show("unknown", now=2e9) is False
    monkeypatch.setenv("CI", "true")
    assert hints.show("no_plan", now=2e9) is False
    monkeypatch.delenv("CI")
    monkeypatch.setenv("AV_NO_HINTS", "1")
    assert hints.show("no_plan", now=2e9) is False
    monkeypatch.delenv("AV_NO_HINTS")
    assert CliRunner().invoke(cli, ["stats", "--hints", "off"]).output.strip() == "Upgrade tips are off."
    assert hints.show("no_plan", now=2e9) is False
    result = CliRunner().invoke(cli, ["--output", "json", "stats", "--hints", "on"])
    assert json.loads(result.output)["data"] == {"hints": "on"} and hints.enabled()
    from python.av_core import outputmode

    monkeypatch.setattr(outputmode, "current_output_mode", lambda: "json")
    assert hints.show("no_plan", now=3e9) is False
    hints._path().write_text("[]", encoding="utf-8")
    assert hints.enabled()
    monkeypatch.setattr(sys.stderr, "isatty", lambda: False, raising=False)
    monkeypatch.setattr(outputmode, "current_output_mode", lambda: "text")
    assert hints.show("no_plan", now=4e9) is False
