"""refs (reflog, tags, revision errors), actionlog publishing and the update checker's failure modes."""
import json
import types

import pytest

from python.av_engine import refs
from python.av_engine import actionlog
from python.av_cli import update_check
from python.av_engine.refs import RevisionError, TagError


@pytest.fixture
def repo(tmp_path):
    for sub in ("refs/heads", "refs/tags", "tags", "logs", "commits"):
        (tmp_path / ".av" / sub).mkdir(parents=True)
    return tmp_path


def test_reflog_skips_corrupt_lines_and_parents_read_either_shape(repo):
    refs.append_reflog(repo, "HEAD", None, "a" * 40, "commit")
    log = repo / ".av" / "logs" / "HEAD"
    log.write_text(log.read_text() + "{bad\n")
    assert [e["action"] for e in refs.read_reflog(repo)] == ["commit"]
    assert refs.commit_parents({"parent_hash": "p"}) == ["p"]
    assert refs.commit_parents({"parent_hash": None}) == []
    assert refs.commit_parents(None) == []
    assert refs.list_branches(repo / "missing") == {}


def test_tag_bodies_that_cannot_be_read_and_nested_tag_cleanup(repo):
    tag = repo / ".av" / "refs" / "tags"
    assert refs.TAGS
    path = repo / ".av" / refs.TAGS / "release" / "v1"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("t" * 40 + "\nobject: deadbeef\n")
    info = refs.read_tag(repo, "release/v1")
    assert info["annotated"] is True and info["tag"] is None
    (repo / ".av" / "tags" / "deadbeef.json").write_text("{bad")
    assert refs.read_tag(repo, "release/v1")["tag"] is None
    assert refs.delete_tag(repo, "release/v1") == "t" * 40
    assert not path.parent.exists() and tag.exists()
    with pytest.raises(TagError):
        refs.delete_tag(repo, "release/v1")


def test_revision_errors(repo):
    with pytest.raises(RevisionError):
        refs.resolve_rev(repo, "~~~bad rev")
    with pytest.raises(RevisionError, match="no commits"):
        refs.resolve_rev(repo, "HEAD")
    (repo / ".av" / refs.HEADS / "x").write_text("a" * 40)
    (repo / ".av" / refs.TAGS).mkdir(parents=True, exist_ok=True)
    (repo / ".av" / refs.TAGS / "x").write_text("b" * 40)
    with pytest.raises(RevisionError, match="both a branch and a tag"):
        refs.resolve_rev(repo, "x")


def test_action_log_reading_and_publishing(repo, monkeypatch):
    log = actionlog._log_path(repo)
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text('{"action": "a"}\n\n{broken\n')
    assert actionlog.read_actions(repo) == [{"action": "a"}]

    class Client:
        server_url = "http://reg"
        ok = True

        def __init__(self):
            self.session = types.SimpleNamespace(post=lambda url, json: types.SimpleNamespace(status_code=self.status))

        status = 200

        def upload_object(self, path, object_id):
            return self.ok

    client = Client()
    assert actionlog.publish_action_log(repo, client, "p", "r")
    client.status = 500
    assert actionlog.publish_action_log(repo, client, "p") is None
    client.ok = False
    assert actionlog.publish_action_log(repo, client, "p") is None
    log.unlink()
    assert actionlog.publish_action_log(repo, client, "p") is None


def test_update_check_tolerates_bad_files_and_responses(tmp_path, monkeypatch):
    import requests

    cfg = tmp_path / "cfg.json"
    cfg.write_text("{bad")
    monkeypatch.setattr(update_check, "USER_CONFIG_PATH", cfg)
    assert update_check.load_user_config()["auto_update"] in (True, False)

    def boom(*a, **k):
        raise requests.RequestException("offline")

    monkeypatch.setattr(requests, "get", boom)
    assert update_check._fetch_latest_version() is None
    assert update_check.list_versions() is None
    assert update_check._is_outdated("dev", "1.0") is True

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"releases": {"not-a-version": ["f"], "also-bad": ["f"], "gone": []}}

    monkeypatch.setattr(requests, "get", lambda *a, **k: Response())
    assert update_check.list_versions() == ["not-a-version", "also-bad"]
    assert json is not None
