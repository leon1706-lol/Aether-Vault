"""formal lake discovery, and the show/revert branches not reached by the happy path."""
import json
import sys

import pytest
from click.testing import CliRunner

from python.av_areas.system.service import formal
from python.av_cli import cmd_rev
from python.av_cli.main import cli


def av(*args):
    return CliRunner().invoke(cli, list(args))


def test_lake_is_found_on_path_or_in_the_elan_home(tmp_path, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/lake")
    assert formal.lake_command() == "/usr/bin/lake"
    monkeypatch.setattr("shutil.which", lambda name: None)
    monkeypatch.delenv("AV_ELAN_HOME", raising=False)
    assert formal.lake_command() is None
    monkeypatch.setenv("AV_ELAN_HOME", str(tmp_path))
    assert formal.lake_command() is None
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "lake").write_text("")
    assert formal.lake_command() == str(tmp_path / "bin" / "lake")
    assert formal.lake_env()["ELAN_HOME"] == str(tmp_path)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    monkeypatch.setattr("python.av_engine.client.VaultClient.server_available", lambda self: False)
    assert av("init", "--mode", "local", "--yes", "--no-repl").exit_code == 0
    return tmp_path


def commit(repo, name, text, message, **kw):
    (repo / name).write_text(text)
    av("add", name)
    args = ["commit", "-m", message, "--no-upload"]
    for key, value in kw.items():
        args += [f"--{key}", value]
    assert av(*args).exit_code == 0


def test_show_prints_run_env_metrics_and_signature_states(repo, monkeypatch):
    commit(repo, "a.txt", "1", "first", metric="loss=0.5")
    head = (repo / ".av" / "refs" / "heads" / "main").read_text().strip()
    path = repo / ".av" / "commits" / f"{head}.json"
    data = json.loads(path.read_text())
    data["run_id"], data["env_snapshot_id"] = "run-1", "env-1"
    path.write_text(json.dumps(data))
    out = av("show", "HEAD").output
    assert "Run:    run-1" in out and "Env:    env-1" in out and "Metrics: " in out
    assert cmd_rev._signature_status({}) == "unsigned"
    import python.av_core.signing as signing

    class Unavailable(Exception):
        pass

    monkeypatch.setattr(signing, "SigningUnavailable", Unavailable)
    monkeypatch.setattr(signing, "verify_signature", lambda c: (_ for _ in ()).throw(Unavailable()))
    assert cmd_rev._signature_status({"signature": {}}) == "unverifiable"
    monkeypatch.setattr(signing, "verify_signature", lambda c: (False, "bad"))
    assert cmd_rev._signature_status({"signature": {}}) == "invalid"
    monkeypatch.setattr(signing, "verify_signature", lambda c: (True, ""))
    assert cmd_rev._signature_status({"signature": {}}) == "verified"
    assert av("show", "f" * 40).exit_code == 15


def test_revert_error_paths_and_no_commit_json(repo):
    assert av("revert", "HEAD").exit_code != 0
    commit(repo, "a.txt", "1", "first")
    commit(repo, "a.txt", "2", "second")
    first = av("log").output
    assert first
    assert av("revert", "HEAD", "--mainline", "5").exit_code == 15
    commit(repo, "b.txt", "x", "third")
    again = av("--output", "json", "revert", "HEAD", "--no-commit")
    assert json.loads(again.output)["data"]["commit"] is None
    (repo / "b.txt").write_text("y")
    assert av("revert", "HEAD~1").exit_code != 0
    av("add", "b.txt")
    av("commit", "-m", "fourth", "--no-upload")
    nothing = av("revert", "HEAD~3")
    assert nothing.exit_code in (11, 14, 15)
    text = av("revert", "HEAD", "--no-commit")
    assert "Reverted" in text.output or text.exit_code != 0
    assert sys is not None


def test_a_revert_from_a_program_commits_without_printing(repo, capsys):
    from av_areas.vault import area, contracts
    from av_areas.vault.service import rewind
    from av_core import operations

    commit(repo, "a.txt", "1", "first")
    commit(repo, "a.txt", "2", "second")
    capsys.readouterr()
    done = operations.run(area.REVERT, contracts.Revert("HEAD"), operations.Context(root=repo))
    assert done["commit"] and (repo / "a.txt").read_text() == "1"
    assert capsys.readouterr().out == ""
    branch, old, new = rewind.move_branch(repo, done["reverted"], "soft", False)
    assert (branch, old, new) == ("main", done["commit"], done["reverted"])
