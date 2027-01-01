"""`av registry export` / `restore` against a scripted registry client."""
import hashlib
import json

import pytest
from click.testing import CliRunner

from python.av_areas.governance.command import registry as cmd_registry
from python.av_areas.governance.service import archive
from python.av_cli.main import cli
from av_engine import remote

pytestmark = pytest.mark.usefixtures("export_signing_key")

OBJ = b"object-bytes"
H = hashlib.sha256(OBJ).hexdigest()
COMMIT = {"hash": "c" * 64, "tree": {"m.bin": {"hash": H, "size": 12}}}


class Resp:
    def __init__(self, status=200, body=None):
        self.status_code, self._body, self.text = status, body, json.dumps(body)

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


class Session:
    def __init__(self, ref_fail=False, tag_detail_fails=False, runs_fail=False, post_status=201):
        self.posts, self.puts = [], []
        self.opts = (ref_fail, tag_detail_fails, runs_fail, post_status)

    def get(self, url, timeout=0):
        ref_fail, tag_detail_fails, runs_fail, _ = self.opts
        if "/api/commits" in url:
            return Resp(200, {"commits": [COMMIT]})
        if "kind=tag" in url:
            return Resp(200, {"p/tags/v1": "c" * 64})
        if "/api/refs/p/tags" in url:
            if tag_detail_fails:
                raise RuntimeError("no detail")
            return Resp(200, {"meta": {"message": "m"}})
        if "/api/refs" in url:
            return Resp(200, {"p/main": "c" * 64})
        if "/api/runs" in url:
            if runs_fail:
                raise RuntimeError("runs down")
            return Resp(200, {"runs": [{"id": "r"}]})
        raise AssertionError(url)

    def post(self, url, **kw):
        self.posts.append(url)
        return Resp(self.opts[3], {})

    def put(self, url, **kw):
        self.puts.append((url, kw["json"]))
        return Resp(200 if not self.opts[0] else 500, {})


class Client:
    server_url = "http://reg"

    def __init__(self, session, up=True, download=True):
        self.session, self.up, self.download = session, up, download

    def server_available(self):
        return self.up

    def download_object(self, h, dest):
        if self.download:
            dest.write_bytes(OBJ)
        return self.download


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    assert CliRunner().invoke(cli, ["init", "--mode", "local", "--yes", "--no-repl"]).exit_code == 0

    def use(**kw):
        client_kw = {k: kw.pop(k) for k in ("up", "download") if k in kw}
        sess = Session(**kw)
        monkeypatch.setattr(remote, "registry", lambda root: Client(sess, **client_kw))
        return sess

    return tmp_path, use


def av(*args):
    return CliRunner().invoke(cli, list(args))


def test_export_then_restore_roundtrip(setup):
    root, use = setup
    use()
    out = root / "archive"
    exported = av("--output", "json", "registry", "export", str(out), "--project", "p")
    data = json.loads(exported.output)["data"]
    assert data["commits"] == 1 and data["tags"] == 1 and data["runs"] == 1 and data["objects_ok"] == 1
    manifest = json.loads((out / "manifest.json").read_text())
    assert manifest["tags"]["p/tags/v1"]["meta"] == {"message": "m"}
    resumed = json.loads(av("--output", "json", "registry", "export", str(out)).output)["data"]
    assert resumed["objects_resumed"] == 1 and resumed["objects_ok"] == 1
    assert "Exported to" in av("registry", "export", str(out), "--no-resume").output

    sess = use(post_status=409)
    restored = json.loads(av("--output", "json", "registry", "restore", str(out)).output)["data"]
    assert restored["objects_duplicate"] == 1 and restored["commits_duplicate"] == 1
    assert restored["refs"] == 1 and restored["tags"] == 1 and restored["failed"] == 0
    assert any(body.get("kind") == "tag" for _, body in sess.puts)
    again = json.loads(av("--output", "json", "registry", "restore", str(out)).output)["data"]
    assert again["objects_resumed"] == 1 and again["commits_resumed"] == 1
    assert "Restored:" in av("registry", "restore", str(out), "--no-resume").output


def test_export_degraded_registry(setup):
    root, use = setup
    use(tag_detail_fails=True, runs_fail=True, download=False)
    out = root / "a"
    text = av("registry", "export", str(out))
    assert "1 FAILED" in text.output and "failed" in text.output
    manifest = json.loads((out / "manifest.json").read_text())
    assert manifest["runs"] == [] and manifest["tags"]["p/tags/v1"]["meta"] is None
    use(up=False)
    assert av("registry", "export", str(out)).exit_code == 13
    assert av("registry", "restore", str(out)).exit_code == 13


def test_restore_failures(setup):
    root, use = setup
    use()
    assert av("registry", "restore", str(root / "missing")).exit_code == 15
    out = root / "arc"
    (out / "objects").mkdir(parents=True)
    shard = out / "objects" / H[:2]
    shard.mkdir()
    (shard / H[2:]).write_bytes(b"tampered")
    bad = hashlib.sha256(b"x").hexdigest()
    (out / "manifest.json").write_text(json.dumps({
        "objects": [{"hash": H}, {"hash": bad}], "commits": [{"hash": "d" * 64}],
        "refs": {"p/main": "d" * 64}, "tags": {"p/tags/v": {"commit_hash": "d" * 64}}}))
    use(ref_fail=True, post_status=500)
    failed = av("registry", "restore", str(out), "--allow-unsigned")
    assert failed.exit_code == 15 and "CORRUPT archive shard" in failed.output and "missing shard" in failed.output
    assert "Restore INCOMPLETE" in failed.output
    as_json = json.loads(av("--output", "json", "registry", "restore", str(out), "--allow-unsigned").output)["data"]
    assert as_json["failed"] == 5


def test_state_file_corruption_and_helpers(tmp_path):
    (tmp_path / ".export-state.json").write_text("{not json")
    assert archive._load_state(tmp_path, "export")["completed_objects"] == []
    with pytest.raises(SystemExit) as exc:
        cmd_registry.ctx_exit(3)
    assert exc.value.code == 3


def test_restore_refuses_a_substituted_manifest_unless_allowed(setup):
    root, use = setup
    use()
    out = root / "signed"
    assert json.loads(av("--output", "json", "registry", "export", str(out)).output)["data"]["signed"] is True
    key = json.loads((out / "manifest.sig").read_text())["public_key"]
    assert av("registry", "restore", str(out), "--trusted-key", key).exit_code == 0
    assert av("registry", "restore", str(out), "--trusted-key", "00" * 32).exit_code == 15
    manifest = json.loads((out / "manifest.json").read_text())
    manifest["commits"] = []
    (out / "manifest.json").write_text(json.dumps(manifest))
    assert av("registry", "restore", str(out), "--no-resume").exit_code == 15
    assert av("registry", "restore", str(out), "--no-resume", "--allow-unsigned").exit_code == 0
    (out / "manifest.sig").unlink()
    assert av("registry", "restore", str(out), "--no-resume").exit_code == 15
