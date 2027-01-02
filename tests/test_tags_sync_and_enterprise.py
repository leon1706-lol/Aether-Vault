"""Tag queue/flush/fetch against a fake registry, and the enterprise device-code login loop."""
import json
import types

import pytest
from click.testing import CliRunner

from python.av_engine import session_store
from python.av_engine import tags_sync
from python.av_cli import enterprise
from python.av_engine import refs as _refs
from python.av_cli.core import load_config
from python.av_cli.main import cli


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    run = lambda *a: CliRunner().invoke(cli, list(a))
    assert run("init", "--mode", "local", "--yes", "--no-repl").exit_code == 0
    (tmp_path / "f.txt").write_text("x")
    assert run("add", "f.txt").exit_code == 0
    done = run("--output", "json", "commit", "-m", "m", "--no-upload")
    assert done.exit_code == 0, done.output
    (tmp_path / ".av" / "pending_push").unlink(missing_ok=True)
    return tmp_path


def head(repo):
    from python.av_cli.core import resolve_rev

    return resolve_rev(repo, "HEAD")


class Registry:
    def __init__(self, outcomes=None, up=True, tags=None, meta=None):
        self.outcomes, self.up, self.tags, self.meta, self.calls = outcomes or {}, up, tags or {}, meta or {}, []

    def server_available(self):
        return self.up

    def put_tag(self, ref, target, meta, force):
        self.calls.append(("put", ref, force))
        return self.outcomes.get(ref, "ok")

    def delete_tag(self, ref):
        self.calls.append(("delete", ref))
        return self.outcomes.get(ref, "gone")

    def list_tags(self, project):
        return self.tags

    def get_ref_full(self, ref):
        return {"meta": self.meta} if self.meta else None


def test_pending_file_corruption_is_reported(repo):
    from python.av_engine.exceptions import CorruptStateError

    (repo / ".av" / "pending_tags").write_text('{"not": "a list"}')
    with pytest.raises(CorruptStateError):
        tags_sync.load_pending_tags(repo)
    (repo / ".av" / "pending_tags").write_text("[]")
    tags_sync.queue_tag(repo, "v1", "t", remote="other")
    assert tags_sync.load_pending_tags(repo)[0]["remote"] == "other"
    tags_sync._save(repo, [])
    assert not (repo / ".av" / "pending_tags").exists()


def test_flush_covers_every_outcome(repo):
    cfg = load_config(repo)
    project = cfg["project_id"]
    commit = head(repo)
    tags_sync.queue_tag(repo, "gone", None, delete=True)
    for name in ("a", "b", "c", "d", "e"):
        tags_sync.queue_tag(repo, name, commit)
    client = Registry(outcomes={f"{project}/tags/b": "exists", f"{project}/tags/c": "unreachable"})
    result = tags_sync.flush_pending_tags(repo, client, cfg)
    assert result["conflicts"] == ["b"] and result["pushed"] == 2 and result["queued"] == 3
    assert ("delete", f"{project}/tags/gone") in client.calls
    assert tags_sync.flush_pending_tags(repo, Registry(up=False), cfg)["queued"] == 3


def test_flush_waits_for_unpushed_commits(repo):
    cfg = load_config(repo)
    tags_sync.queue_tag(repo, "w", "pending-commit")
    (repo / ".av" / "pending_push").write_text(json.dumps([{"commit_hash": "pending-commit"}]))
    client = Registry()
    result = tags_sync.flush_pending_tags(repo, client, cfg)
    assert result["pushed"] == 0 and result["queued"] == 1 and not client.calls


def test_tag_meta_and_create_delete_list(repo):
    commit = head(repo)
    reg = Registry()
    made = tags_sync.create_tag(repo, "v1", commit, message="release", client=reg)
    assert made["annotated"] and made["pushed"] and tags_sync.tag_meta(repo, "v1")["message"] == "release"
    assert tags_sync.tag_meta(repo, "nope") is None
    tags_sync.create_tag(repo, "light", commit, client=reg)
    assert tags_sync.tag_meta(repo, "light") is None
    listed = {r["name"]: r for r in tags_sync.list_tags(repo)}
    assert listed["v1"]["message"] == "release" and listed["light"]["message"] is None
    assert [r["name"] for r in tags_sync.list_tags(repo, "v*")] == ["v1"]
    gone = tags_sync.delete_tag(repo, "light", client=reg)
    assert gone["deleted"] == "light"


def test_create_tag_survives_signing_failure_and_respects_protection(repo, monkeypatch):
    import python.av_core.signing as signing

    monkeypatch.setattr(signing, "sign_payload", lambda body, root: (_ for _ in ()).throw(RuntimeError("no key")))
    commit = head(repo)
    assert tags_sync.create_tag(repo, "v2", commit, message="m", client=Registry())["annotated"]
    monkeypatch.setattr(signing, "sign_payload", lambda body, root: "sig")
    tags_sync.create_tag(repo, "v3", commit, message="m", client=Registry())
    assert "signature" in tags_sync.tag_meta(repo, "v3")
    import python.av_engine.policies as policy_store

    monkeypatch.setattr(policy_store, "load_policies", lambda root: {"tag:v*": {"protect_tag": True}, "tag:x": {}, "val": {}})
    assert tags_sync.protected_pattern(repo, "v1") == "v*" and tags_sync.protected_pattern(repo, "x") is None
    tags_sync.create_tag(repo, "v1", commit, client=Registry())
    with pytest.raises(tags_sync.TagProtected):
        tags_sync.create_tag(repo, "v1", commit, force=True, client=Registry())


def test_fetch_tags_outcomes(repo):
    cfg = load_config(repo)
    project = cfg["project_id"]
    commit = head(repo)
    _refs.write_tag(repo, "same", commit)
    _refs.write_tag(repo, "moved", commit)
    tags = {f"{project}/tags/same": commit, f"{project}/tags/moved": "other", f"{project}/tags/ghost": "f" * 64,
            f"{project}/tags/new": commit, f"{project}/tags/annotated": commit, "elsewhere/tags/x": commit}
    reg = Registry(tags=tags, meta={"tagger": "t", "message": "hi", "junk": 1})
    result = tags_sync.fetch_tags(repo, reg, cfg)
    assert result["conflicts"] == ["moved"] and result["missing_commit"] == ["ghost"]
    assert set(result["received"]) == {"new", "annotated"}
    assert _refs.read_tag(repo, "new")["tag"]["message"] == "hi"
    bad = Registry(tags={f"{project}/tags/bad name": commit})
    assert tags_sync.fetch_tags(repo, bad, cfg)["received"] == []


# ---- enterprise ----------------------------------------------------------------------

class Http:
    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def _go(self, method, url, **k):
        self.calls.append((method, url))
        for (m, suffix), reply in self.routes.items():
            if m == method and url.endswith(suffix):
                if isinstance(reply, list):
                    reply = reply.pop(0) if len(reply) > 1 else reply[0]
                if isinstance(reply, Exception):
                    raise reply
                return reply
        raise AssertionError(f"unrouted {method} {url}")

    def get(self, url, **k): return self._go("GET", url, **k)
    def post(self, url, **k): return self._go("POST", url, **k)


def R(status=200, body=None):
    return types.SimpleNamespace(status_code=status, json=lambda: body)


@pytest.fixture
def login_env(tmp_path, monkeypatch):
    import requests

    saved = {}
    monkeypatch.setattr(session_store, "save_session", lambda **kw: saved.update(kw))
    monkeypatch.setattr(session_store, "load_session", lambda: saved or None)
    monkeypatch.setattr(session_store, "clear_session", lambda: saved.clear())
    monkeypatch.setattr(enterprise.ui, "print_step", lambda *a, **k: None)
    monkeypatch.setattr(enterprise.time, "sleep", lambda s: None)
    import webbrowser

    monkeypatch.setattr(webbrowser, "open", lambda url: (_ for _ in ()).throw(RuntimeError("no browser")))

    def install(routes):
        http = Http(routes)
        monkeypatch.setattr(requests, "get", http.get)
        monkeypatch.setattr(requests, "post", http.post)
        return http

    return install, saved


DEVICE = {"device_code": "dc", "verification_uri_complete": "http://v", "user_code": "U", "interval": 0, "expires_in": 600}
ONE = R(200, {"providers": [{"id": "p1", "kind": "oidc"}]})


def test_resolve_url_with_and_without_repo(repo):
    assert enterprise._resolve_url(None) == "http://localhost:8000"
    assert enterprise._resolve_url(repo) == load_config(repo)["remote_url"]


def test_login_provider_discovery_failures(login_env):
    install, saved = login_env
    p = enterprise.DeviceCodeEnterpriseAuthProvider()
    install({("GET", "/api/sso-providers"): ConnectionError("x")})
    assert p.login() is None
    install({("GET", "/api/sso-providers"): R(200, {"providers": [{"id": "a", "kind": "oidc"}, {"id": "b", "kind": "oidc"}]})})
    assert p.login() is None
    install({("GET", "/api/sso-providers"): R(500)})
    assert p.login() is None


def test_login_device_start_failures(login_env):
    install, saved = login_env
    p = enterprise.DeviceCodeEnterpriseAuthProvider(provider_id="p1")
    install({("POST", "/device/code"): ConnectionError("x")})
    assert p.login() is None
    install({("POST", "/device/code"): R(503)})
    assert p.login() is None


def test_login_polls_until_token_and_records_identity(login_env):
    install, saved = login_env
    http = install({("GET", "/api/sso-providers"): ONE, ("POST", "/device/code"): R(200, DEVICE),
                    ("POST", "/device/token"): [ConnectionError("blip"), R(400, {"detail": {"error": "authorization_pending"}}),
                                                R(400, ValueError), R(200, {"access_token": "T"})],
                    ("GET", "/whoami"): R(200, {"username": "dee", "tenant_id": "t1"})})
    # a body whose json() raises
    http.routes[("POST", "/device/token")][2] = types.SimpleNamespace(status_code=400, json=lambda: (_ for _ in ()).throw(ValueError()))
    session = enterprise.DeviceCodeEnterpriseAuthProvider().login()
    assert session.token == "T" and session.org_id == "t1" and saved["username"] == "dee"
    assert enterprise.DeviceCodeEnterpriseAuthProvider().current_session().token == "T"
    assert enterprise.DeviceCodeEnterpriseAuthProvider().refresh().token == "T"
    enterprise.DeviceCodeEnterpriseAuthProvider().logout()
    assert enterprise.DeviceCodeEnterpriseAuthProvider().current_session() is None


def test_login_expiry_and_whoami_failure(login_env):
    install, saved = login_env
    install({("POST", "/device/code"): R(200, DEVICE),
             ("POST", "/device/token"): R(400, {"detail": {"error": "expired_token"}})})
    assert enterprise.DeviceCodeEnterpriseAuthProvider(provider_id="p").login() is None
    install({("POST", "/device/code"): R(200, {**DEVICE, "expires_in": -1})})
    assert enterprise.DeviceCodeEnterpriseAuthProvider(provider_id="p").login() is None
    install({("POST", "/device/code"): R(200, DEVICE), ("POST", "/device/token"): R(200, {"access_token": "T"}),
             ("GET", "/whoami"): ConnectionError("x")})
    s = enterprise.DeviceCodeEnterpriseAuthProvider(provider_id="p").login()
    assert s.org_id == ""
    install({("POST", "/device/code"): R(200, DEVICE), ("POST", "/device/token"): R(200, {"access_token": "T"}),
             ("GET", "/whoami"): R(401)})
    assert enterprise.DeviceCodeEnterpriseAuthProvider(provider_id="p").login().org_id == ""


def test_run_enterprise_login_flow(login_env, monkeypatch):
    install, saved = login_env
    install({("GET", "/api/sso-providers"): R(200, {"providers": []})})
    assert enterprise.run_enterprise_login_flow() is False
    saved.update(token="t", url="u")
    assert enterprise.run_enterprise_login_flow() is True
