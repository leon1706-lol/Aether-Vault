"""`storage.commit_changes`: a commit that does not come from the working tree (the overlay's commit path)."""
from __future__ import annotations

import json

import pytest
from click.testing import CliRunner

from av_cli.main import cli
from av_sdk import storage


def av(*args):
    result = CliRunner().invoke(cli, list(args))
    assert result.exit_code == 0, result.output
    return result


@pytest.fixture
def project(repo):
    (repo / "a.txt").write_bytes(b"alpha\n")
    (repo / "b.txt").write_bytes(b"bravo\n")
    av("add", ".")
    av("commit", "-m", "one", "--no-upload")
    return repo, storage.open_repository(repo)


def tree_of(repo, commit):
    return json.loads((repo / ".av" / "commits" / f"{commit}.json").read_text())["tree"]


def test_changes_become_one_commit_on_a_new_branch_and_the_working_tree_is_untouched(project, tmp_path):
    repo, repository = project
    base = repository.resolve("HEAD").commit
    new = tmp_path / "new.bin"
    new.write_bytes(b"charlie\n")
    index_before = (repo / ".av" / "index").read_bytes()
    result = storage.commit_changes(repository, base, "overlay-x", {"c.txt": new, "b.txt": None, "a.txt": new}, "from overlay")
    tree = tree_of(repo, result.commit)
    assert sorted(tree) == ["a.txt", "c.txt"] and tree["c.txt"]["hash"] == tree["a.txt"]["hash"] and tree["c.txt"]["size"] == 8
    assert (repo / ".av" / "refs" / "heads" / "overlay-x").read_text().strip() == result.commit
    assert (repo / ".av" / "index").read_bytes() == index_before and (repo / "a.txt").read_bytes() == b"alpha\n"
    assert not (repo / "a.txt.av-pointer").exists() and not (tmp_path / "new.bin.av-pointer").exists()
    assert json.loads((repo / ".av" / "commits" / f"{result.commit}.json").read_text())["parents"] == [base]
    assert repository.resolve("overlay-x").commit == result.commit


def test_a_moved_branch_is_refused_and_nothing_is_written(project, tmp_path):
    repo, repository = project
    base = repository.resolve("HEAD").commit
    new = tmp_path / "n"
    new.write_bytes(b"x")
    first = storage.commit_changes(repository, base, "side", {"n.txt": new}, "first")
    commits_before = sorted(p.name for p in (repo / ".av" / "commits").iterdir())
    with pytest.raises(storage.StorageError) as caught:
        storage.commit_changes(repository, base, "side", {"m.txt": new}, "second")
    assert caught.value.reason == "branch_moved" and caught.value.exit_code == 14
    assert sorted(p.name for p in (repo / ".av" / "commits").iterdir()) == commits_before
    again = storage.commit_changes(repository, first.commit, "side", {"m.txt": new}, "second")
    assert again.commit != first.commit


def test_the_checked_out_branch_needs_a_clean_folder_and_the_folder_follows(project, tmp_path):
    repo, repository = project
    head = (repo / ".av" / "HEAD").read_text().strip().split("refs/heads/")[1]
    new = tmp_path / "n"
    new.write_bytes(b"x")

    def refused(changes):
        with pytest.raises(storage.StorageError) as caught:
            storage.commit_changes(repository, repository.resolve("HEAD").commit, head, changes, "m")
        assert caught.value.reason == "branch_moved"
        return str(caught.value)

    (repo / "a.txt").write_bytes(b"edited\n")
    assert "uncommitted" in refused({"n.txt": new})
    (repo / "a.txt").write_bytes(b"alpha\n")
    (repo / "n.txt").write_bytes(b"mine\n")
    assert "in the way" in refused({"n.txt": new}) and (repo / "n.txt").read_bytes() == b"mine\n"
    (repo / "n.txt").unlink()

    result = storage.commit_changes(repository, repository.resolve("HEAD").commit, head, {"n.txt": new, "b.txt": None}, "m")
    assert (repo / "n.txt").read_bytes() == b"x" and not (repo / "b.txt").exists() and (repo / "a.txt").read_bytes() == b"alpha\n"
    assert repository.resolve("HEAD").commit == result.commit
    status = json.loads(av("--output", "json", "status").output)["data"]
    assert not any(status[key] for key in ("staged", "modified", "deleted") if key in status), status


def test_no_change_and_bad_input(project, tmp_path):
    repo, repository = project
    base = repository.resolve("HEAD").commit
    same = tmp_path / "same"
    same.write_bytes(b"alpha\n")
    with pytest.raises(storage.StorageError) as caught:
        storage.commit_changes(repository, base, "side", {"a.txt": same}, "m")
    assert caught.value.exit_code == 11
    with pytest.raises(storage.StorageError) as caught:
        storage.commit_changes(repository, base, "side", {"../escape": same}, "m")
    assert caught.value.reason == "commit_refused"
    with pytest.raises(storage.StorageError):
        storage.commit_changes(repository, "f" * 64, "side", {"x": same}, "m")


def test_the_result_is_a_sound_repository(project, tmp_path):
    repo, repository = project
    new = tmp_path / "n"
    new.write_bytes(b"x" * 100)
    storage.commit_changes(repository, repository.resolve("HEAD").commit, "side", {"n.txt": new}, "m")
    out = CliRunner().invoke(cli, ["--output", "json", "fsck"])
    assert out.exit_code == 0 and json.loads(out.output)["data"]["sound"] is True


@pytest.mark.parametrize("name", ["a/b", "..", "-x "])
def test_a_branch_name_that_is_not_flat_is_refused(repo, name):
    repository = storage.open_repository(repo)
    with pytest.raises(storage.StorageError, match="name"):
        storage.commit_changes(repository, None, name, {}, "m")
    assert not (repo / ".av" / "refs" / "heads" / "a").exists()


def test_a_branch_that_moved_twice_is_refused_at_once(project, tmp_path):
    repo, repository = project
    base = repository.resolve("HEAD").commit
    new = tmp_path / "n"
    new.write_bytes(b"x")
    first = storage.commit_changes(repository, base, "side", {"n.txt": new}, "first")
    second = storage.commit_changes(repository, first.commit, "side", {"m.txt": new}, "second")
    with pytest.raises(storage.StorageError) as caught:
        storage.commit_changes(repository, base, "side", {"o.txt": new}, "third")
    assert caught.value.reason == "branch_moved"
    assert repository.resolve("side").commit == second.commit
