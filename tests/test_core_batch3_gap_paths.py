"""core.py: legacy tree restore, detached-HEAD commits, push outcome messages and the auth-failure queue path."""
import json

import pytest
from click.testing import CliRunner

from python.av_cli import core
from python.av_cli.main import cli
from _engine_patch import patch_engine  # noqa: E402


def av(*args):
    return CliRunner().invoke(cli, list(args))


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    monkeypatch.setattr("python.av_engine.client.VaultClient.server_available", lambda self: False)
    assert av("init", "--mode", "local", "--yes", "--no-repl").exit_code == 0
    return tmp_path


def head(repo):
    return (repo / ".av" / "refs" / "heads" / "main").read_text().strip()


class FakeClient:
    server_url = "http://reg"

    def __init__(self, online=True, has_object=False):
        self.online, self.has_object, self.downloads = online, has_object, []

    def server_available(self):
        return self.online

    def download_object(self, h, dest):
        self.downloads.append(h)
        dest.write_bytes(b"payload")
        return True


def test_legacy_trees_restore_pointers_from_cache_or_server(repo, capsys):
    from python.av_engine.index import Index

    cached, remote = "a" * 64, "b" * 64
    obj = repo / ".av" / "objects" / cached[:2] / cached[2:]
    obj.parent.mkdir(parents=True)
    obj.write_bytes(b"cached")
    tree = {"code": {"c.py": "c" * 64},
            "artifacts": {"cached.bin": {"hash": cached, "size": 6, "pointer": True},
                          "remote.bin": {"hash": remote, "size": 7, "pointer": True},
                          "plain.bin": {"hash": "d" * 64, "size": 1}}}
    client = FakeClient()
    idx = Index(repo)
    core._materialize_tree(repo, client, tree, idx)
    assert (repo / "cached.bin").read_bytes() == b"cached" and (repo / "remote.bin").read_bytes() == b"payload"
    assert client.downloads == [remote] and "Downloading remote.bin..." in capsys.readouterr().out


def test_missing_objects_without_a_server_leave_the_tree_untouched(repo):
    from python.av_engine.index import Index

    tree = {"f.bin": {"hash": "e" * 64, "size": 3, "type": "file"}}
    with pytest.raises(core.MissingObjectError, match="working tree was not touched"):
        core._materialize_tree(repo, FakeClient(online=False), tree, Index(repo))


def test_a_server_that_cannot_supply_an_object_leaves_the_tree_untouched(repo, monkeypatch):
    from python.av_engine import sync
    from python.av_engine.index import Index

    (repo / "keep.txt").write_text("old")
    monkeypatch.setattr(sync, "ensure_objects_local", lambda *a: None)  # online, yet the object never arrives
    tree = {"keep.txt": {"hash": "a" * 64, "size": 3, "type": "file"}}
    with pytest.raises(core.MissingObjectError, match="could not supply them.*working tree was not touched"):
        core._materialize_tree(repo, FakeClient(), tree, Index(repo))
    assert (repo / "keep.txt").read_text() == "old"


def test_a_validation_failure_while_fetching_surfaces_as_a_cli_error(repo, monkeypatch):
    from python.av_engine import sync
    from python.av_engine.index import Index

    monkeypatch.setattr(sync, "ensure_objects_local", lambda *a: (_ for _ in ()).throw(core.ValidationError("bad object")))
    with pytest.raises(core.click.ClickException, match="bad object"):
        core._materialize_tree(repo, FakeClient(), {"f": {"hash": "f" * 64, "size": 1}}, Index(repo))


def test_commits_on_a_detached_head_move_head_itself(repo):
    (repo / "a.txt").write_text("1")
    av("add", "a.txt")
    av("commit", "-m", "one", "--no-upload")
    first = head(repo)
    assert av("checkout", first).exit_code == 0
    (repo / "b.txt").write_text("2")
    av("add", "b.txt")
    assert av("commit", "-m", "two", "--no-upload").exit_code == 0
    detached = (repo / ".av" / "HEAD").read_text().strip()
    assert len(detached) == 64 and detached != first
    (repo / "c.txt").write_text("3")
    av("add", "c.txt")
    assert av("commit", "-m", "three", "--no-upload").exit_code == 0
    assert json.loads((next((repo / ".av" / "commits").glob(f"{(repo / '.av' / 'HEAD').read_text().strip()}.json"))).read_text())["parents"] == [detached]


def commit_online(repo, monkeypatch, **client):
    from python.av_engine import client as client_mod

    monkeypatch.setattr(client_mod.VaultClient, "server_available", lambda self: True)
    for name, value in client.items():
        monkeypatch.setattr(client_mod.VaultClient, name, value)
    (repo / "n.txt").write_text(str(len(list(repo.iterdir()))))
    av("add", "n.txt")
    return av("commit", "-m", "online")


def test_push_failure_messages(repo, monkeypatch):
    out = commit_online(repo, monkeypatch, upload_object=lambda self, *a, **k: True, push_commit=lambda self, *a, **k: False,
                        batch_check_objects=lambda self, *a, **k: [], object_exists=lambda self, *a: True).output
    assert "Push failed — commit queued for retry" in out
    out = commit_online(repo, monkeypatch, upload_object=lambda self, *a, **k: True, push_commit=lambda self, *a, **k: True,
                        update_ref=lambda self, *a, **k: False).output
    assert "Ref update failed — commit queued for retry" in out


def test_a_rejected_token_during_the_queue_flush_keeps_the_commit_queued(repo, monkeypatch):
    from python.av_engine import client as client_mod

    def rejected(*a, **k):
        raise client_mod.AuthenticationError("401")

    patch_engine(monkeypatch, "flush_pending_push", rejected)
    result = commit_online(repo, monkeypatch, upload_object=lambda self, *a, **k: False, push_commit=lambda self, *a, **k: False)
    assert result.exit_code == 0
    assert core.load_pending_push(repo)


def test_pointer_files_are_never_staged_as_content(repo):
    (repo / "x.bin.av-pointer").write_text("version aether-vault-pointer v1\nhash-sha256 " + "a" * 64 + "\nsize 1\noriginal-path x.bin\n")
    assert av("add", "x.bin.av-pointer").exit_code == 0
    index = repo / ".av" / "index"
    assert not index.exists() or "x.bin.av-pointer" not in json.loads(index.read_text())["entries"]
