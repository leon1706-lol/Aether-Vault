"""Direct unit tests for av_engine.remotes, av_engine.refs and av_engine.tags_sync (the F-phase modules)."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from av_engine import refs
from av_engine import tags_sync
from av_engine import remotes
from av_engine import remote
from av_cli import admin_http
from av_cli.core import _EXIT_CODES


def test_remote_names_and_urls_are_validated():
    assert remotes.check_name("backup-1") == "backup-1"
    for bad in ("", "-x", "a b", "x" * 65):
        with pytest.raises(remotes.RemoteConfigError):
            remotes.check_name(bad)
    assert remotes.check_url("https://h:8000/") == "https://h:8000"
    for bad in ("ftp://h", "h:8000", "http://", ""):
        with pytest.raises(remotes.RemoteConfigError):
            remotes.check_url(bad)


def test_remote_lifecycle_on_a_config_dict():
    cfg = {"remote_url": "http://o:1"}
    assert list(remotes.list_remotes(cfg)) == ["origin"]
    cfg = remotes.add_remote(cfg, "b", "http://b:2")
    assert remotes.get_remote(cfg, "b") == {"name": "b", "url": "http://b:2"}
    with pytest.raises(remotes.RemoteConfigError):
        remotes.add_remote(cfg, "b", "http://x:3")
    with pytest.raises(remotes.RemoteConfigError):
        remotes.add_remote(cfg, "origin", "http://x:3")
    cfg = remotes.set_url(cfg, "origin", "http://o:9")
    assert cfg["remote_url"] == "http://o:9"
    cfg = remotes.rename_remote(cfg, "b", "c")
    assert "c" in remotes.list_remotes(cfg) and "b" not in remotes.list_remotes(cfg)
    for call in (lambda: remotes.remove_remote(cfg, "origin"), lambda: remotes.rename_remote(cfg, "origin", "z"),
                 lambda: remotes.get_remote(cfg, "nope")):
        with pytest.raises(remotes.RemoteConfigError):
            call()
    assert "c" not in remotes.list_remotes(remotes.remove_remote(cfg, "c"))


def test_ref_moves_are_logged_and_head_follows(tmp_path):
    (tmp_path / ".av").mkdir()
    refs.set_head(tmp_path, "ref: refs/heads/main", "init")
    refs.write_ref(tmp_path, "refs/heads/main", "a" * 64, "commit")
    refs.write_ref(tmp_path, "refs/heads/main", "b" * 64, "commit")
    refs.write_ref(tmp_path, "refs/heads/main", "b" * 64, "noop")
    assert refs.head_state(tmp_path) == ("main", "b" * 64)
    assert refs.branch_tip(tmp_path, "main") == "b" * 64 and refs.list_branches(tmp_path) == {"main": "b" * 64}
    log = refs.read_reflog(tmp_path, "HEAD")
    assert [e["new"] for e in log] == ["b" * 64, "a" * 64] and log[1]["old"] == ""
    assert len(refs.read_reflog(tmp_path, "refs/heads/main", limit=1)) == 1
    refs.set_head(tmp_path, "c" * 64, "checkout")
    assert refs.head_state(tmp_path) == (None, "c" * 64)


def test_tags_are_immutable_unless_forced(tmp_path):
    (tmp_path / ".av").mkdir()
    refs.write_tag(tmp_path, "v1", "a" * 64)
    assert refs.read_tag(tmp_path, "v1")["target"] == "a" * 64 and refs.tag_names(tmp_path) == ["v1"]
    with pytest.raises(refs.TagError) as exc:
        refs.write_tag(tmp_path, "v1", "b" * 64)
    assert "--force" in str(exc.value)
    refs.write_tag(tmp_path, "v1", "b" * 64, force=True)
    with pytest.raises(refs.TagError):
        refs.write_tag(tmp_path, "bad name", "a" * 64)
    refs.delete_tag(tmp_path, "v1")
    with pytest.raises(refs.TagError):
        refs.delete_tag(tmp_path, "v1")
    assert refs.commit_parents({"parents": ["p"]}) == ["p"] and refs.commit_parents(None) == []


def test_pending_tags_queue_round_trips_and_rejects_corruption(tmp_path):
    (tmp_path / ".av").mkdir()
    assert tags_sync.load_pending_tags(tmp_path) == []
    tags_sync.queue_tag(tmp_path, "v1", "a" * 64)
    assert [e["name"] for e in tags_sync.load_pending_tags(tmp_path)] == ["v1"]
    assert tags_sync._remote_of({}) == tags_sync.ORIGIN and tags_sync._remote_of({"remote": "b"}) == "b"
    (tmp_path / ".av" / "pending_tags").write_text("{not json", encoding="utf-8")
    with pytest.raises(Exception, match="can't be read"):
        tags_sync.load_pending_tags(tmp_path)


class _Session:
    def __init__(self, status, body=None, raises=False):
        self.status, self.body, self.raises = status, body or {}, raises

    def request(self, method, url, json=None, params=None):
        if self.raises:
            raise OSError("down")
        return SimpleNamespace(status_code=self.status, text=json_dumps(self.body), json=lambda: self.body)


def json_dumps(obj):
    return json.dumps(obj)


@pytest.mark.parametrize("status,body,raises,code", [
    (403, {"detail": "tenant_denied"}, False, "tenant_denied"),
    (403, {"detail": "needs admin"}, False, "scope_denied"),
    (404, {}, False, "validation"),
    (500, {}, False, "validation"),
    (200, {}, True, "unreachable_queued"),
])
def test_admin_http_maps_failures_to_documented_exit_codes(monkeypatch, tmp_path, status, body, raises, code):
    import av_engine.client as client_module

    monkeypatch.setattr(remote, "resolve_remote", lambda root: ("http://x", "t"))
    monkeypatch.setattr(client_module, "VaultClient", lambda *a: SimpleNamespace(session=_Session(status, body, raises), server_url="http://x"))
    with pytest.raises(SystemExit) as exc:
        admin_http.call(tmp_path, "tenant list", "GET", "/api/tenants")
    assert exc.value.code == _EXIT_CODES[code]


def test_admin_http_returns_the_body_on_success(monkeypatch, tmp_path):
    import av_engine.client as client_module

    monkeypatch.setattr(remote, "resolve_remote", lambda root: ("http://x", "t"))
    monkeypatch.setattr(client_module, "VaultClient", lambda *a: SimpleNamespace(session=_Session(200, {"ok": 1}), server_url="http://x"))
    assert admin_http.call(tmp_path, "c", "GET", "/p") == {"ok": 1}
