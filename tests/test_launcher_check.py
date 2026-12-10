"""`av doctor` warns when `av`/`av-native` on PATH belongs to another Python."""
import json
import os

from click.testing import CliRunner

from python.av_cli import launcher_check
from python.av_cli.main import cli


def test_own_launcher_is_not_foreign(tmp_path):
    own = os.path.normcase(os.path.realpath(tmp_path))
    assert launcher_check.foreign_launchers(lambda name: str(tmp_path / name), {own}) == []


def test_other_pythons_launcher_is_reported(tmp_path):
    own = os.path.normcase(os.path.realpath(tmp_path / "mine"))
    hits = launcher_check.foreign_launchers(lambda name: str(tmp_path / "other" / name), {own})
    assert hits == [str(tmp_path / "other" / "av"), str(tmp_path / "other" / "av-native")]


def test_nothing_on_path_is_fine():
    assert launcher_check.foreign_launchers(lambda name: None, set()) == []


def test_doctor_warns_about_a_foreign_launcher(repo, monkeypatch):
    monkeypatch.setattr(launcher_check, "foreign_launchers", lambda: ["C:/other/Scripts/av.exe"])
    result = CliRunner().invoke(cli, ["--output", "json", "doctor"])
    messages = [c["message"] for c in json.loads(result.output)["data"]["checks"]]
    assert any("different Python" in m and "C:/other/Scripts/av.exe" in m for m in messages)


def test_doctor_is_ok_with_the_own_launcher(repo, monkeypatch):
    monkeypatch.setattr(launcher_check, "foreign_launchers", lambda: [])
    result = CliRunner().invoke(cli, ["--output", "json", "doctor"])
    levels = {c["message"]: c["level"] for c in json.loads(result.output)["data"]["checks"]}
    assert levels["`av` on PATH belongs to this Python"] == "ok"
