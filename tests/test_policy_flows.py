"""`av policy` set/list/remove, promote decisions, enforce_policy and policy packs."""
import hashlib
import json
import types

import pytest
from click.testing import CliRunner

from python.av_engine import casobj
from python.av_areas.evaluation.command import policy as cmd_policy
from python.av_cli.main import cli
from av_engine import remote


def av(*args):
    return CliRunner().invoke(cli, list(args))


def data(result):
    assert result.exit_code == 0, result.output
    return json.loads(result.output)["data"]


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    from python.av_engine.client import VaultClient

    monkeypatch.setattr(VaultClient, "server_available", lambda self: False)
    assert av("init", "--mode", "local", "--yes", "--no-repl").exit_code == 0
    return tmp_path


def commit(repo, text, message, **metrics):
    (repo / "a.txt").write_text(text)
    av("add", "a.txt")
    args = ["--output", "json", "commit", "-m", message, "--no-upload"]
    for k, v in metrics.items():
        args += ["--metric", f"{k}={v}"]
    return data(av(*args))


def test_set_list_remove_validation(repo):
    assert "No policies armed" in av("policy", "list").output
    assert av("policy", "set", "main", "loss").exit_code == 15
    assert av("policy", "set", "main", "loss", "<").exit_code == 15
    assert av("policy", "set", "main", "--threshold", "1").exit_code == 15
    assert av("policy", "set", "main").exit_code == 15
    assert av("policy", "set", "main", "--protect-tag").exit_code == 15
    ok = data(av("--output", "json", "policy", "set", "main", "loss", "<", "--threshold", "0.5", "--require-signature"))
    assert ok["policy"] == {"metric": "loss", "op": "<", "threshold": 0.5, "require_signature": True}
    assert "Policy armed" in av("policy", "set", "dev", "acc", ">", "--baseline-ref", "main~1").output
    assert "tag:release/*" in av("policy", "set", "tag:release/*", "--protect-tag").output
    listed = av("policy", "list").output
    assert "main:" in listed and "dev:" in listed
    assert set(data(av("--output", "json", "policy", "list"))["policies"]) == {"main", "dev", "tag:release/*"}
    (repo / ".av" / "policies.json").write_text("{broken")
    assert cmd_policy.load_policies(repo) == {}


def test_promote_metric_gate(repo):
    commit(repo, "1", "base", loss=0.9)
    av("policy", "set", "main", "loss", "<", "--threshold", "0.5")
    denied = av("--output", "json", "promote", "--into", "main")
    assert denied.exit_code == 16 and json.loads(denied.output)["error"]["code"] == "policy_denied"
    assert "DENIED" in av("promote").output
    dry = data(av("--output", "json", "promote", "--dry-run"))
    assert dry["decision"] == "deny" and dry["rule"] == "metric:loss<"
    assert "[DRY RUN] DENY" in av("promote", "--dry-run").output
    forced = data(av("--output", "json", "promote", "--force"))
    assert forced["forced"] is True and forced["rule"] == "force"
    commit(repo, "2", "good", loss=0.1)
    assert data(av("--output", "json", "promote", "--dry-run"))["decision"] == "allow"
    passed = av("promote")
    assert passed.exit_code == 0 and "Policy PASS" in passed.output
    assert data(av("--output", "json", "promote"))["allowed"] is True
    assert av("promote", "nonexistent-candidate").exit_code == 15


def test_promote_signature_and_branch_switch(repo):
    commit(repo, "1", "base", loss=0.1)
    av("branch", "dev")
    av("policy", "set", "dev", "--require-signature")
    sig_dry = data(av("--output", "json", "promote", "--into", "dev", "--dry-run"))
    assert sig_dry["decision"] == "deny" and sig_dry["rule"] == "require_signature"
    assert av("promote", "--into", "dev").exit_code == 16
    assert av("promote", "--into", "nobranch").exit_code in (11, 15)
    av("policy", "remove", "dev")
    assert av("promote", "--into", "dev").exit_code == 0
    av("checkout", "main")
    assert data(av("--output", "json", "promote", "--into", "dev"))["allowed"] is True


def test_enforce_policy_direct(repo, monkeypatch):
    seen = []
    monkeypatch.setattr(cmd_policy, "_report_policy_outcome", lambda root, d, r: seen.append((d, r)))
    cmd_policy.enforce_policy(repo, "main", {}, lambda ref: None)
    cmd_policy.save_policies(repo, {"main": {"require_signature": True}, "dev": {"metric": "loss", "op": "<", "baseline_ref": "x"}})
    monkeypatch.setattr(cmd_policy, "candidate_is_signed", lambda root, ref: (True, "ok"))
    cmd_policy.enforce_policy(repo, "main", {}, lambda ref: None)
    assert seen[-1] == ("allow", "require_signature")
    monkeypatch.setattr(cmd_policy, "candidate_is_signed", lambda root, ref: (False, "unsigned"))
    with pytest.raises(SystemExit) as exc:
        cmd_policy.enforce_policy(repo, "main", {}, lambda ref: None)
    assert exc.value.code == 16 and seen[-1] == ("deny", "require_signature")
    cmd_policy.enforce_policy(repo, "dev", {"loss": 0.1}, lambda ref: {"loss": 0.5})
    assert seen[-1] == ("allow", "metric:loss<")
    with pytest.raises(SystemExit):
        cmd_policy.enforce_policy(repo, "dev", {"loss": 0.9}, lambda ref: {"loss": 0.5})


def test_candidate_signature_unavailable(repo, monkeypatch):
    first = commit(repo, "1", "base")
    from python.av_core import signing

    monkeypatch.setattr(signing, "verify_signature", lambda c: (_ for _ in ()).throw(signing.SigningUnavailable("no lib")))
    signed, reason = cmd_policy.candidate_is_signed(repo, first["hash"])
    assert signed is False and reason


def test_ref_resolution_and_metric_walk(repo):
    a = commit(repo, "1", "a", loss=0.7)["hash"]
    b = commit(repo, "2", "b")["hash"]
    assert cmd_policy._resolve_ref_ancestor(repo, "main~1") == a
    assert cmd_policy._resolve_ref_ancestor(repo, "HEAD") == b
    assert cmd_policy._resolve_ref_ancestor(repo, a) == a
    assert cmd_policy._resolve_ref_ancestor(repo, "main~9") is None
    assert cmd_policy._latest_metrics_for_ref(repo, "HEAD") == {"loss": 0.7}
    assert cmd_policy._latest_metrics_for_ref(repo, "0" * 64) is None


def test_report_policy_outcome_is_best_effort(repo, monkeypatch):
    from av_areas.evaluation.service import policy as service
    from python.av_engine import client as client_mod

    monkeypatch.setattr(service, "resolve_run_id", lambda root: "run1")
    calls = []

    class C:
        def __init__(self, *a):
            pass

        def report_run_policy_outcome(self, run, decision, rule):
            calls.append((run, decision, rule))

    monkeypatch.setattr(client_mod, "VaultClient", C)
    cmd_policy._report_policy_outcome(repo, "allow", "r")
    assert calls == [("run1", "allow", "r")]
    monkeypatch.setattr(service, "resolve_run_id", lambda root: None)
    cmd_policy._report_policy_outcome(repo, "allow", "r")
    monkeypatch.setattr(service, "resolve_run_id", lambda root: (_ for _ in ()).throw(RuntimeError("x")))
    cmd_policy._report_policy_outcome(repo, "deny", None)
    assert len(calls) == 1


class Resp:
    def __init__(self, status=200, body=None):
        self.status_code, self._body, self.text = status, body, json.dumps(body)

    def json(self):
        return self._body


class PackClient:
    server_url = "http://reg"

    def __init__(self, routes, up=True, upload=True):
        self.routes, self.up, self.upload = routes, up, upload
        self.session = types.SimpleNamespace(get=self.get, post=self.post)
        self.downloaded = []

    def server_available(self):
        return self.up

    def upload_object(self, path, oid):
        return self.upload

    def download_object(self, oid, path):
        self.downloaded.append(oid)

    def get(self, url, params=None):
        return self.routes["get"](url)

    def post(self, url, json=None):
        return self.routes["post"](url, json)


def pack_row(object_id, prev=None, bad_chain=False):
    chain = hashlib.sha256(f"{prev or ''}:{object_id}".encode()).hexdigest()
    return {"id": "pk1", "object_id": object_id, "prev_id": prev, "chain_hash": "bad" if bad_chain else chain,
            "published_by": "dee", "created_at": "now"}


def test_policy_pack_commands(repo, monkeypatch):
    doc = repo / "pack.json"
    doc.write_text(json.dumps({"rules": 1}))
    client = PackClient({"get": lambda url: Resp(404, {}), "post": lambda url, body: Resp(201, {"id": "pk1"})})
    monkeypatch.setattr(remote, "registry", lambda root: client)
    assert "published" in av("policy", "pack", "publish", str(doc), "--no-sign").output
    out = data(av("--output", "json", "policy", "pack", "publish", str(doc)))
    assert out["prev_id"] is None and out["object_id"]
    client.routes["get"] = lambda url: Resp(200, {"id": "prev0001"})
    assert "prev: prev0001" in av("policy", "pack", "publish", str(doc)).output
    client.routes["post"] = lambda url, body: Resp(500, {"e": 1})
    assert av("policy", "pack", "publish", str(doc)).exit_code == 15
    client.upload = False
    assert av("policy", "pack", "publish", str(doc)).exit_code == 13
    client.up = False
    assert av("policy", "pack", "publish", str(doc)).exit_code == 13
    client.up = True
    bad = repo / "bad.json"
    bad.write_text("not json")
    assert av("policy", "pack", "publish", str(bad)).exit_code == 15
    arr = repo / "arr.json"
    arr.write_text("[1]")
    assert av("policy", "pack", "publish", str(arr)).exit_code == 15


def test_policy_pack_show_log_verify(repo, monkeypatch):
    oid = casobj.write_object(repo, {"rules": 1})
    row = pack_row(oid, prev="p0")
    client = PackClient({"get": lambda url: Resp(200, row), "post": None})
    monkeypatch.setattr(remote, "registry", lambda root: client)
    shown = av("policy", "pack", "show", "pk1").output
    assert "chain_hash" in shown and "signed: False" in shown
    assert data(av("--output", "json", "policy", "pack", "show", "pk1"))["document"] == {"rules": 1}
    client.routes["get"] = lambda url: Resp(404, {})
    assert av("policy", "pack", "show", "x").exit_code == 15
    assert av("policy", "pack", "verify", "x").exit_code == 15
    client.routes["get"] = lambda url: Resp(200, {"policy_packs": [row]})
    assert "pk1" in av("policy", "pack", "log", "--project", "p").output
    assert data(av("--output", "json", "policy", "pack", "log"))["policy_packs"][0]["id"] == "pk1"
    client.routes["get"] = lambda url: Resp(500, {})
    assert "No policy packs" in av("policy", "pack", "log").output
    client.routes["get"] = lambda url: Resp(200, row)
    assert "chain: OK" in av("policy", "pack", "verify", "pk1").output
    assert data(av("--output", "json", "policy", "pack", "verify", "pk1"))["chain_ok"] is True
    broken = pack_row(oid, bad_chain=True)
    client.routes["get"] = lambda url: Resp(200, broken)
    assert av("policy", "pack", "verify", "pk1").exit_code == 15
    assert av("--output", "json", "policy", "pack", "verify", "pk1").exit_code == 15
    missing = pack_row("f" * 64)
    client.routes["get"] = lambda url: Resp(200, missing)
    assert "signature" in av("policy", "pack", "verify", "pk1").output
    assert "f" * 64 in client.downloaded
    av("policy", "pack", "show", "pk1")
    client.up = False
    assert av("policy", "pack", "log").exit_code == 13
