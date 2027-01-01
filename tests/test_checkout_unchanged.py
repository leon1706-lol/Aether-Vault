"""checkout, reset --hard, pull and merge leave a file alone only when it already holds the target's content."""
import os

import pytest
from click.testing import CliRunner

from python.av_cli.main import cli
from python.av_engine import materialize


def av(*args):
    result = CliRunner().invoke(cli, list(args))
    assert result.exit_code == 0, result.output
    return result.output


@pytest.fixture
def two_branches(tmp_path, monkeypatch):
    """main and other: `same.txt` is equal on both, `differs.txt` is not."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    from python.av_engine.client import VaultClient

    monkeypatch.setattr(VaultClient, "server_available", lambda self: False)
    av("init", "--mode", "local", "--yes", "--no-repl")
    (tmp_path / "same.txt").write_text("stays")
    (tmp_path / "differs.txt").write_text("one")
    av("add", ".")
    av("commit", "-m", "one", "--no-upload")
    av("branch", "other")
    (tmp_path / "differs.txt").write_text("two!")
    av("add", "differs.txt")
    av("commit", "-m", "two", "--no-upload")
    return tmp_path


def written(monkeypatch) -> list[str]:
    paths: list[str] = []
    real = materialize.materialize_file

    def note(repo_root, client, rel_path, *args, **kwargs):
        paths.append(rel_path)
        real(repo_root, client, rel_path, *args, **kwargs)

    monkeypatch.setattr(materialize, "materialize_file", note)
    return paths


def test_a_branch_switch_writes_only_what_differs(two_branches, monkeypatch):
    paths = written(monkeypatch)
    before = os.stat(two_branches / "same.txt").st_mtime_ns
    av("checkout", "other")
    assert paths == ["differs.txt"]
    assert (two_branches / "differs.txt").read_text() == "one"
    assert os.stat(two_branches / "same.txt").st_mtime_ns == before
    assert "Nothing to commit" in av("status")


def test_an_edited_file_that_is_equal_on_both_sides_is_restored(two_branches):
    (two_branches / "same.txt").write_text("edit!")  # same size, new time
    av("checkout", "other", "--force")
    assert (two_branches / "same.txt").read_text() == "stays"


def test_a_staged_file_is_restored(two_branches):
    (two_branches / "same.txt").write_text("staged")
    av("add", "same.txt")
    av("reset", "--hard", "HEAD", "--yes")
    assert (two_branches / "same.txt").read_text() == "stays"


def test_a_missing_file_is_restored(two_branches):
    (two_branches / "same.txt").unlink()
    av("checkout", "other", "--force")
    assert (two_branches / "same.txt").read_text() == "stays"


def test_a_link_in_place_of_the_file_is_never_written_through(two_branches):
    target = two_branches / "elsewhere.bin"
    target.write_text("other")
    (two_branches / "same.txt").unlink()
    try:
        os.symlink(target, two_branches / "same.txt")
    except (OSError, NotImplementedError):
        pytest.skip("this system does not let the test make a link")
    result = CliRunner().invoke(cli, ["checkout", "other", "--force"])
    assert result.exit_code == 15 and "the target is a link" in result.output
    assert (two_branches / "same.txt").is_symlink() and target.read_text() == "other"


def test_an_unchanged_file_whose_stored_object_is_gone_still_stops_the_switch(two_branches):
    import hashlib

    digest = hashlib.sha256(b"stays").hexdigest()
    (two_branches / ".av" / "objects" / digest[:2] / digest[2:]).unlink()
    result = CliRunner().invoke(cli, ["checkout", "other"])
    assert result.exit_code != 0 and "same.txt" in result.output
    assert (two_branches / "differs.txt").read_text() == "two!"
