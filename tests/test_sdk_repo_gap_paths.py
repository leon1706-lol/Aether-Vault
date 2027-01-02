"""av_sdk.Repo: staging skips, fetch/show error mapping, log on a missing commit, and signed improver documents."""
import types

import pytest
from click.testing import CliRunner

from av_sdk import Repo, SDKError
from av_engine.exceptions import AetherVaultException, NetworkError
from python.av_cli.main import cli


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    assert CliRunner().invoke(cli, ["init", "--mode", "local", "--yes", "--no-repl"]).exit_code == 0
    (tmp_path / "a.txt").write_text("1")
    return Repo(str(tmp_path))


def test_wrapped_validation_maps_library_errors(repo):
    def boom():
        raise AetherVaultException("bad input")

    with pytest.raises(SDKError) as exc:
        Repo._wrap_validation(boom)
    assert exc.value.code == "validation"
    with pytest.raises(SDKError):
        Repo._wrap_validation(lambda: (_ for _ in ()).throw(SDKError("validation", "x")))
    assert Repo._wrap_validation(lambda: 5) == 5


def test_add_skips_pointer_files(repo, tmp_path):
    (tmp_path / "big.bin.av-pointer").write_text("{}")
    result = repo.add("big.bin.av-pointer", "a.txt")
    assert result["count"] == 1


def test_fetch_maps_network_and_library_errors(repo, monkeypatch):
    from av_engine import sync

    repo.add("a.txt")
    repo.commit("c", no_upload=True)
    monkeypatch.setattr(Repo, "_client", lambda self, *a: types.SimpleNamespace())
    monkeypatch.setattr(sync, "resolve_fetch_targets", lambda *a, **k: [])
    monkeypatch.setattr(sync, "download_selected_objects", lambda *a: (_ for _ in ()).throw(NetworkError("down")))
    with pytest.raises(SDKError) as exc:
        repo.fetch(["a.txt"])
    assert exc.value.code == "unreachable_queued"
    monkeypatch.setattr(sync, "download_selected_objects", lambda *a: (_ for _ in ()).throw(AetherVaultException("bad")))
    with pytest.raises(SDKError) as exc:
        repo.fetch(["a.txt"])
    assert exc.value.code == "validation"


def test_show_maps_a_missing_commit(repo, monkeypatch):
    from av_areas.vault.service import history_view
    from av_engine import handoff

    repo.add("a.txt")
    first = repo.commit("c", no_upload=True)["hash"]
    with monkeypatch.context() as patched:
        patched.setattr(handoff, "load_commit", lambda root, commit: None)
        with pytest.raises(SDKError, match="not stored locally"):
            repo.show(first)
    monkeypatch.setattr(history_view, "show_data", lambda root, rev: (_ for _ in ()).throw(AetherVaultException("bad rev")))
    with pytest.raises(SDKError, match="bad rev"):
        repo.show("HEAD")


def test_log_stops_at_a_commit_that_is_not_stored(repo, tmp_path):
    repo.add("a.txt")
    first = repo.commit("one", no_upload=True)["hash"]
    (tmp_path / "a.txt").write_text("2")
    repo.add("a.txt")
    repo.commit("two", no_upload=True)
    (tmp_path / ".av" / "commits" / f"{first}.json").unlink()
    assert [c["message"] for c in repo.log()] == ["two"]


class Client:
    server_url = "http://reg"

    def __init__(self):
        self.posts = []
        self.session = types.SimpleNamespace(post=self.post)

    def server_available(self):
        return True

    def upload_object(self, path, object_id):
        return True

    def post(self, url, json=None, **kwargs):
        self.posts.append(json)
        return types.SimpleNamespace(status_code=201, json=lambda: {}, text="")


def test_signed_improver_documents_carry_the_signature(repo, monkeypatch):
    from av_engine import casobj

    client = Client()
    monkeypatch.setattr("av_engine.remote.require_online", lambda root, why: client)
    monkeypatch.setattr("av_engine.remote.registry", lambda root: client)
    monkeypatch.setattr(casobj, "sign_object", lambda doc, root: {"algo": "ed25519", "sig": "s"})
    written = []
    real = casobj.write_object
    monkeypatch.setattr(casobj, "write_object", lambda root, doc: (written.append(doc), real(root, doc))[1])
    assert repo.improver_register(sign=True)["signed"] is True
    repo.improver_propose("diff", "why")
    assert all(doc["signature"]["algo"] == "ed25519" for doc in written)
    assert len(written) == 2
