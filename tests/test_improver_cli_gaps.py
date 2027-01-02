# ruff: noqa: F811
"""av improver text output, failure paths, corrupt local state and the policy gate's signature rule."""
import json
import sys
from pathlib import Path

from click.testing import CliRunner

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_improver import _fake_client, _FakeRegistry, fake_reg  # noqa: E402,F401,F811

from python.av_cli import cmd_improver  # noqa: E402
from python.av_cli.main import cli  # noqa: E402
from av_engine import remote
from av_core.errors import AVError
from av_areas.agents.service import change_sets, promotion
from av_areas.agents.service import improver as improver_service


def invoke(*args):
    return CliRunner().invoke(cli, list(args))


def invoke_json(*args):
    return CliRunner().invoke(cli, ["--output", "json", *args])


def test_corrupt_policy_file_and_outside_paths(repo):
    promotion.policy_path(repo).parent.mkdir(parents=True, exist_ok=True)
    promotion.policy_path(repo).write_text("{broken")
    assert cmd_improver.load_improver_policies(repo) == {}
    outside = repo.parent / "outside.py"
    outside.write_text("x")
    hashed = improver_service.hash_paths(repo, (str(outside), str(repo / "missing.py")))
    assert len(hashed) == 1 and hashed[0]["path"].endswith("outside.py")
    assert improver_service.is_within(outside, repo) is False


def test_show_prints_manifest_counts(repo, fake_reg):
    (repo / "agent.py").write_text("print(1)")
    registered = json.loads(invoke_json("improver", "register", "--code", "agent.py", "--no-sign").output)["data"]["id"]
    text = invoke("improver", "show", registered)
    assert text.exit_code == 0 and "code files: 1" in text.output and "prompt files: 0" in text.output
    assert "tool-schema files: 0" in text.output and "signed: False" in text.output
    shown = json.loads(invoke_json("improver", "show", registered).output)["data"]
    assert shown["id"] == registered and shown["manifest"]


def test_propose_failures_review_and_apply_text(repo, fake_reg, monkeypatch):
    invoke("improver", "register", "--no-sign")
    diff = repo / "p.diff"
    diff.write_text("--- a\n+++ b\n")
    proposed = invoke("improver", "propose", "--diff", str(diff), "--rationale", "why", "--risk", "medium")
    assert proposed.exit_code == 0 and "proposed against improver" in proposed.output
    cs_id = next(iter(fake_reg.change_sets))

    bad_review = invoke("improver", "review", cs_id, "--approve")
    assert bad_review.exit_code == 0 and "approved" in bad_review.output
    assert invoke("improver", "review", cs_id, "--approve").exit_code == 15
    applied = invoke("improver", "apply", cs_id)
    assert applied.exit_code == 0 and "applied -> improver" in applied.output

    rejected = invoke("improver", "propose", "--diff", str(diff), "--rationale", "again")
    second = [k for k in fake_reg.change_sets if k != cs_id][0]
    out = invoke("improver", "review", second, "--reject")
    assert rejected.exit_code == 0 and "rejected" in out.output

    import python.av_engine.client as client_module

    original = client_module.VaultClient.upload_object
    monkeypatch.setattr(client_module.VaultClient, "upload_object", lambda self, *a, **k: False)
    assert invoke("improver", "propose", "--diff", str(diff), "--rationale", "x").exit_code == 13
    assert invoke("improver", "register", "--no-sign").exit_code == 13
    monkeypatch.setattr(client_module.VaultClient, "upload_object", original)

    monkeypatch.setattr(fake_reg, "create_change_set", lambda body: (400, {"detail": "no"}))
    rejected_proposal = invoke("improver", "propose", "--diff", str(diff), "--rationale", "x")
    assert rejected_proposal.exit_code == 15 and "rejected the proposal" in rejected_proposal.output


def test_apply_reports_mint_failure_and_builds_empty_manifest(repo, fake_reg, monkeypatch):
    invoke("improver", "register", "--no-sign")
    diff = repo / "p.diff"
    diff.write_text("d")
    invoke("improver", "propose", "--diff", str(diff), "--rationale", "r")
    cs_id = next(iter(fake_reg.change_sets))
    invoke("improver", "review", cs_id, "--approve")
    monkeypatch.setattr(fake_reg, "create_improver", lambda body: (500, {"detail": "down"}))
    failed = invoke("improver", "apply", cs_id)
    assert failed.exit_code == 15 and "Failed to mint" in failed.output

    import python.av_engine.client as client_module

    class Down(client_module.VaultClient):
        def upload_object(self, *a, **k):
            return True

    oid = change_sets.empty_manifest(repo, Down("http://x"))
    assert len(oid) == 64


def test_policy_list_text_and_signature_rule(repo, fake_reg, monkeypatch):
    assert "No improver policies armed." in invoke("improver", "policy", "list").output
    invoke("improver", "policy", "set", "main", "--require-signature")
    listed = invoke("improver", "policy", "list")
    assert "main:" in listed.output and "require_signature" in listed.output
    improver_id = json.loads(invoke_json("improver", "register", "--no-sign").output)["data"]["id"]
    denied = invoke_json("improver", "promote", improver_id, "--dry-run")
    body = json.loads(denied.output)["data"]
    assert body["decision"] == "deny" and body["rule"] == "require_signature"
    missing = invoke_json("improver", "promote", "does-not-exist", "--dry-run")
    assert json.loads(missing.output)["data"]["rule"] == "require_signature"
    fake_reg.improvers[improver_id]["manifest_object_id"] = "f" * 64
    assert json.loads(invoke_json("improver", "promote", improver_id, "--dry-run").output)["data"]["decision"] == "deny"


# ---- the registry's own promotion decision ---------------------------------------------

class _Session:
    def __init__(self, status=200, body=None, error=None):
        self.status, self.body, self.error, self.calls = status, body or {}, error, []

    def post(self, url, json=None, timeout=None):
        self.calls.append((url, json))
        if self.error:
            raise self.error

        class Resp:
            status_code = self.status

            @staticmethod
            def json():
                return self.body

        return Resp()


class _Client:
    server_url = "http://registry"

    def __init__(self, session, available=True):
        self.session, self._available = session, available

    def server_available(self):
        return self._available


def _stub_client(monkeypatch, session, available=True):
    monkeypatch.setattr(remote, "registry", lambda repo_root: _Client(session, available))


def test_server_promotion_returns_the_registry_decision_or_none(repo, monkeypatch):
    body = {"allowed": True, "policy_pack_id": "p1", "rule": None, "reason": "ok"}
    session = _Session(body=body)
    _stub_client(monkeypatch, session)
    assert promotion.server_decision(repo, "imp", "main", False, True) == body
    assert session.calls == [("http://registry/api/improvers/imp/promote",
                              {"into_branch": "main", "force": False, "dry_run": True})]
    _stub_client(monkeypatch, _Session(), available=False)
    assert promotion.server_decision(repo, "imp", "main", False, False) is None
    _stub_client(monkeypatch, _Session(error=RuntimeError("boom")))
    assert promotion.server_decision(repo, "imp", "main", False, False) is None
    _stub_client(monkeypatch, _Session(status=500))
    assert promotion.server_decision(repo, "imp", "main", False, False) is None
    _stub_client(monkeypatch, _Session(status=403))
    with __import__("pytest").raises(AVError) as exc:
        promotion.server_decision(repo, "imp", "main", True, False)
    assert exc.value.code == "scope_denied"


def _promote(repo, monkeypatch, server, *extra):
    calls = []
    monkeypatch.setattr(promotion, "server_decision", lambda *a: calls.append(a) or server)
    result = invoke_json("improver", "promote", "imp-1", *extra)
    return result, calls, repo / ".av" / "improver" / "promoted" / "main"


def test_a_registry_denial_outranks_a_locally_open_gate(repo, monkeypatch):
    denial = {"allowed": False, "policy_pack_id": "p1", "rule": "require_review", "reason": "no approving review"}
    result, calls, pointer = _promote(repo, monkeypatch, denial)
    assert result.exit_code == 19 and not pointer.exists() and len(calls) == 1
    dry, _, _ = _promote(repo, monkeypatch, denial, "--dry-run")
    assert dry.exit_code == 0 and json.loads(dry.output)["data"]["rule"] == "require_review"


def test_a_registry_approval_promotes_and_a_registry_without_a_pack_defers_to_local(repo, monkeypatch):
    approved = {"allowed": True, "policy_pack_id": "p1", "rule": None, "reason": "improver policy satisfied"}
    result, _, pointer = _promote(repo, monkeypatch, approved)
    assert result.exit_code == 0 and pointer.read_text() == "imp-1"
    pointer.unlink()
    no_pack = {"allowed": False, "policy_pack_id": None, "rule": "frozen", "reason": "frozen"}
    result, _, pointer = _promote(repo, monkeypatch, no_pack)
    assert result.exit_code == 0 and pointer.exists()  # no pack policy: the local decision (allow) stands
    pointer.unlink()
    result, _, pointer = _promote(repo, monkeypatch, None)  # registry unreachable: offline promotion still works
    assert result.exit_code == 0 and pointer.exists()


def test_a_locally_denied_promotion_is_never_shown_to_the_registry(repo, fake_reg, monkeypatch):
    invoke("improver", "policy", "set", "main", "--require-signature")
    improver_id = json.loads(invoke_json("improver", "register", "--no-sign").output)["data"]["id"]
    calls = []
    monkeypatch.setattr(promotion, "server_decision", lambda *a: calls.append(a))
    assert invoke_json("improver", "promote", improver_id).exit_code == 16
    assert calls == []
