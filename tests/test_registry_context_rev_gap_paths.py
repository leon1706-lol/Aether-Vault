"""registry export/restore paging and corrupt shards, attest/verify errors, context diff/export, revert guards."""
import hashlib
import json
import types

import pytest
from click.testing import CliRunner

from python.av_cli.main import cli
from av_engine import remote

pytestmark = pytest.mark.usefixtures("export_signing_key")


def av(*args):
    return CliRunner().invoke(cli, list(args))


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    monkeypatch.setattr("python.av_engine.client.VaultClient.server_available", lambda self: False)
    assert av("init", "--mode", "local", "--yes", "--no-repl").exit_code == 0
    (tmp_path / "a.txt").write_text("1")
    av("add", "a.txt")
    assert av("commit", "-m", "first", "--no-upload", "--metric", "loss=1").exit_code == 0
    return tmp_path


class Resp:
    def __init__(self, body=None, status=200):
        self._body, self.status_code = body if body is not None else {}, status

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError("http")


class Server:
    server_url = "http://reg"

    def __init__(self, routes, post_status=201):
        self.routes, self.post_status = routes, post_status
        self.session = types.SimpleNamespace(get=self.get, post=self.post)

    def server_available(self):
        return True

    def download_object(self, h, dest):
        return False

    def get(self, url, timeout=None):
        path = url.replace(self.server_url, "")
        for prefix, body in self.routes.items():
            if path.startswith(prefix):
                return Resp(body(path) if callable(body) else body)
        raise RuntimeError(f"no route {path}")

    def post(self, url, data=None, json=None, timeout=None):
        data and data.read()
        return Resp({}, self.post_status)


def test_export_walks_every_page_of_commits_refs_and_tags(repo, monkeypatch):
    commits = [{"hash": f"{i:040x}", "tree": {}} for i in range(200)]
    refs = {f"b{i}": f"{i:040x}" for i in range(5000)}
    tags = {f"t{i}": f"{i:040x}" for i in range(5000)}

    def commit_page(path):
        return {"commits": commits if "offset=0" in path else []}

    def ref_page(path):
        if "kind=tag" in path:
            return tags if "offset=0" in path else {}
        return refs if "offset=0" in path else {}

    server = Server({"/api/commits": commit_page, "/api/refs?": ref_page, "/api/refs/": {"meta": None},
                     "/api/runs": lambda p: (_ for _ in ()).throw(RuntimeError("no runs"))})
    monkeypatch.setattr(remote, "registry", lambda root: server)
    result = av("--output", "json", "registry", "export", str(repo / "out"))
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)["data"]
    assert (data["commits"], data["refs"], data["tags"], data["runs"]) == (200, 5000, 5000, 0)


def test_restore_skips_corrupt_shards(repo, monkeypatch):
    good = b"payload"
    h_good, h_bad = hashlib.sha256(good).hexdigest(), "f" * 64
    archive = repo / "arc"
    for h, body in ((h_good, good), (h_bad, b"not what the name says")):
        shard = archive / "objects" / h[:2] / h[2:]
        shard.parent.mkdir(parents=True)
        shard.write_bytes(body)
    (archive / "manifest.json").write_text(json.dumps({"objects": [{"hash": h_good}, {"hash": h_bad}, {"hash": "e" * 64}],
                                                       "commits": [], "refs": {}}))
    server = Server({}, post_status=409)
    monkeypatch.setattr(remote, "registry", lambda root: server)
    result = av("registry", "restore", str(archive), "--allow-unsigned")
    assert "CORRUPT archive shard" in result.output and "missing shard" in result.output


def test_attest_and_verify_failure_modes(repo, monkeypatch):
    from python.av_core import signing

    assert "No attestation key" in av("registry", "attest", "abc").output
    cfg = json.loads((repo / ".av" / "config").read_text())
    cfg["attest_key"] = "k"
    (repo / ".av" / "config").write_text(json.dumps(cfg))
    assert "Unknown commit" in av("registry", "attest", "zzz").output
    head = (repo / ".av" / "refs" / "heads" / "main").read_text().strip()

    def unavailable(*a):
        raise signing.SigningUnavailable("install [sign]")

    monkeypatch.setattr(signing, "verify_detached", unavailable)
    detached = repo / "sig.json"
    detached.write_text("{}")
    assert "install [sign]" in av("registry", "verify", head, "--signature", str(detached)).output
    commit_path = repo / ".av" / "commits" / f"{head}.json"
    commit = json.loads(commit_path.read_text())
    commit["signature"] = {"alg": "x", "public_key": "p"}
    commit_path.write_text(json.dumps(commit))
    monkeypatch.setattr(signing, "verify_signature", unavailable)
    assert "install [sign]" in av("registry", "verify", head).output


def test_context_diff_export_markdown_and_errors(repo, monkeypatch):
    av("context", "note", "tried 1e-4")
    assert av("context", "export", "--format", "avh", "--out", str(repo / "c.avh")).exit_code == 0
    assert "Wrote" in av("context", "export", "--format", "md", "--out", str(repo / "c.md")).output
    md = (repo / "c.md").read_text()
    assert "## Metric trend" in md and "## Agent memory" in md and "tried 1e-4" in md
    written = json.loads(av("--output", "json", "context", "export", "--out", str(repo / "d.json")).output)
    assert written["data"]["written"].endswith("d.json")
    assert "# Aether-Vault Context" in av("context", "export", "--format", "md").output
    from av_areas.agents.service import context as context_service

    monkeypatch.setattr(context_service, "validate_handoff", lambda doc: ["broken"])
    assert "failed validation" in av("context", "export").output
    monkeypatch.undo()


def test_context_diff_reports_summary_and_replay_changes(repo):
    av("handoff")
    (repo / "b.txt").write_text("2")
    av("add", "b.txt")
    av("commit", "-m", "second", "--no-upload", "--metric", "loss=2")
    av("context", "note", "second note")
    out = av("context", "diff").output
    assert "context diff vs" in out and "+ note: second note" in out and "~ metric loss: 1" in out


def test_revert_guards(repo):
    first = (repo / ".av" / "refs" / "heads" / "main").read_text().strip()
    assert "out of range" in av("revert", first, "--mainline", "5").output
    assert av("revert", "0" * 40).exit_code == 15
