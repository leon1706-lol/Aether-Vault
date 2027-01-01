"""improver register/propose keep the manifest signature; promote's signature gate reads the manifest object."""
import json

from click.testing import CliRunner

from python.av_engine import casobj
from python.av_cli import cmd_improver
from python.av_cli.main import cli
from av_engine import remote

SIG = {"alg": "ed25519", "sig": "c2ln", "pub": "cHVi"}


class Resp:
    def __init__(self, status=201, body=None):
        self.status_code, self._body, self.text = status, body or {}, ""

    def json(self):
        return self._body


class Session:
    def __init__(self, get_body=None):
        self.posts, self.get_body = [], get_body

    def post(self, url, json=None, **kw):
        self.posts.append((url, json))
        return Resp(201, {})

    def get(self, url, **kw):
        return Resp(200, self.get_body or {})


class FakeClient:
    server_url = "http://fake"

    def __init__(self, get_body=None):
        self.session = Session(get_body)
        self.uploaded = []

    def server_available(self):
        return True

    def upload_object(self, path, object_id, **kw):
        self.uploaded.append(object_id)
        return True

    def download_object(self, object_id, dest):
        return False


def _repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    assert CliRunner().invoke(cli, ["init", "--mode", "local", "--yes", "--no-repl"]).exit_code == 0
    client = FakeClient()
    monkeypatch.setattr(remote, "registry", lambda repo_root: client)
    monkeypatch.setattr(casobj, "sign_object", lambda doc, repo_root: dict(SIG))
    return client


def test_register_stores_the_signed_manifest(tmp_path, monkeypatch):
    client = _repo(tmp_path, monkeypatch)
    (tmp_path / "agent.py").write_text("print(1)")
    result = CliRunner().invoke(cli, ["--output", "json", "improver", "register", "--code", "agent.py"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)["data"]
    assert data["signed"] is True
    stored = casobj.read_object(tmp_path, data["manifest_object_id"])
    assert stored["signature"] == SIG and client.uploaded == [data["manifest_object_id"]]


def test_propose_stores_the_signed_change_set(tmp_path, monkeypatch):
    client = _repo(tmp_path, monkeypatch)
    diff = tmp_path / "p.diff"
    diff.write_text("--- a\n+++ b\n")
    result = CliRunner().invoke(cli, ["--output", "json", "improver", "propose", "--diff", str(diff),
                                      "--rationale", "faster"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)["data"]
    assert casobj.read_object(tmp_path, data["object_id"])["signature"] == SIG
    assert client.uploaded == [data["object_id"]]


def test_parent_manifest_lookup_needs_an_improver_id():
    assert cmd_improver._parent_manifest_object_id(None, None) is None
    assert cmd_improver._parent_manifest_object_id(None, "") is None


def test_signature_gate_reads_the_manifest_object(tmp_path, monkeypatch):
    _repo(tmp_path, monkeypatch)
    manifest = {"kind": "improver_manifest", "code": []}
    manifest_id = casobj.write_object(tmp_path, manifest)
    client = FakeClient({"manifest_object_id": manifest_id})
    seen = []
    monkeypatch.setattr(casobj, "verify_object", lambda doc: (seen.append(doc) or False, "unsigned"))
    allowed, reason, rule = cmd_improver._evaluate_improver_policy(
        tmp_path, client, {"project_id": "p"}, {"require_signature": True}, "cand")
    assert (allowed, rule) == (False, "require_signature") and reason == "require_signature: unsigned"
    assert seen == [manifest]
    monkeypatch.setattr(casobj, "verify_object", lambda doc: (True, "ok"))
    assert cmd_improver._evaluate_improver_policy(
        tmp_path, client, {"project_id": "p"}, {"require_signature": True}, "cand")[0] is True


def test_signature_gate_downloads_a_manifest_it_does_not_hold(tmp_path, monkeypatch):
    _repo(tmp_path, monkeypatch)
    manifest_id = casobj.write_object(tmp_path, {"kind": "improver_manifest", "code": []})
    path = casobj.object_path(tmp_path, manifest_id)
    payload = path.read_bytes()
    path.unlink()
    client = FakeClient({"manifest_object_id": manifest_id})
    client.download_object = lambda oid, dest: (dest.write_bytes(payload), True)[1]
    monkeypatch.setattr(casobj, "verify_object", lambda doc: (doc.get("kind") == "improver_manifest", "bad"))
    allowed, _reason, rule = cmd_improver._evaluate_improver_policy(
        tmp_path, client, {"project_id": "p"}, {"require_signature": True}, "cand")
    assert allowed is True and rule is None and path.read_bytes() == payload
