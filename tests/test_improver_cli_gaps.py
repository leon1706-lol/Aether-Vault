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


def invoke(*args):
    return CliRunner().invoke(cli, list(args))


def invoke_json(*args):
    return CliRunner().invoke(cli, ["--output", "json", *args])


def test_corrupt_policy_file_and_outside_paths(repo):
    cmd_improver._improver_policy_path(repo).parent.mkdir(parents=True, exist_ok=True)
    cmd_improver._improver_policy_path(repo).write_text("{broken")
    assert cmd_improver.load_improver_policies(repo) == {}
    outside = repo.parent / "outside.py"
    outside.write_text("x")
    hashed = cmd_improver._hash_paths(repo, (str(outside), str(repo / "missing.py")))
    assert len(hashed) == 1 and hashed[0]["path"].endswith("outside.py")
    assert cmd_improver._is_within(outside, repo) is False


def test_show_prints_manifest_counts(repo, fake_reg):
    (repo / "agent.py").write_text("print(1)")
    registered = json.loads(invoke_json("improver", "register", "--code", "agent.py", "--no-sign").output)["data"]["id"]
    text = invoke("improver", "show", registered)
    assert text.exit_code == 0 and "code files: 1" in text.output and "prompt files: 0" in text.output
    assert "tool-schema files: 0" in text.output and "signed: False" in text.output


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

    import python.av_cli.client as client_module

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

    import python.av_cli.client as client_module

    class Down(client_module.VaultClient):
        def upload_object(self, *a, **k):
            return True

    oid = cmd_improver._empty_manifest_object_id(repo, Down("http://x"))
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
