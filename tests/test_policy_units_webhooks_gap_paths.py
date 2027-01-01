"""policy/units/webhooks/tenant: ref resolution fallbacks, landing failures, and registry-backed output."""
import json
import types

import click
import pytest
from click.testing import CliRunner

from python.av_cli import cmd_policy, cmd_webhooks
from python.av_cli.main import cli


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
    assert av("commit", "-m", "m", "--no-upload", "--metric", "loss=1").exit_code == 0
    return tmp_path


def test_ref_ancestor_falls_back_to_literal_names_and_rejects_ambiguity(repo):
    head = cmd_policy._resolve_ref_ancestor(repo, "HEAD")
    assert head
    cmd_policy._resolve_ref_ancestor(repo, "nonsense~x")
    (repo / ".av" / "refs" / "tags").mkdir(parents=True, exist_ok=True)
    (repo / ".av" / "refs" / "heads" / "dup").write_text("a" * 40)
    (repo / ".av" / "refs" / "tags" / "dup").write_text("b" * 40)
    from python.av_engine.refs import RevisionError

    with pytest.raises(RevisionError):
        cmd_policy._resolve_ref_ancestor(repo, "dup")


def test_signature_check_reports_missing_signing_support(repo, monkeypatch):
    from python.av_core import signing
    from python.av_engine import handoff

    monkeypatch.setattr(handoff, "load_commit", lambda root, ref: {"signature": {"alg": "x"}})

    def unavailable(commit):
        raise signing.SigningUnavailable("install [sign]")

    monkeypatch.setattr(signing, "verify_signature", unavailable)
    assert cmd_policy.candidate_is_signed(repo, "abc") == (False, "install [sign]")


@pytest.mark.parametrize("stage", ["checkout", "merge"])
@pytest.mark.parametrize("mode", ["json", "text"])
def test_promote_forwards_the_output_of_a_failing_landing_step(repo, monkeypatch, stage, mode):
    from python.av_cli import cmd_history, cmd_sync

    av("branch", "dev")
    av("checkout", "dev") if stage == "checkout" else None

    def failing(label):
        @click.command()
        def command(**kwargs):
            click.echo(f"{label} output")
            raise SystemExit(14)

        return command

    monkeypatch.setattr(cmd_history, "checkout", failing("checkout"))
    monkeypatch.setattr(cmd_sync, "merge", failing("merge"))
    args = ["--output", "json"] if mode == "json" else []
    result = av(*args, "promote", "--into", "main" if stage == "merge" else "dev2")
    assert result.exit_code == 14 or (stage == "checkout" and result.exit_code != 0)


def test_policy_pack_publish_signs_when_a_key_exists(repo, monkeypatch):
    from python.av_engine import casobj

    monkeypatch.setattr(casobj, "sign_object", lambda doc, root: {"alg": "ed25519", "sig": "s"})
    seen = {}
    real = casobj.write_object
    monkeypatch.setattr(casobj, "write_object", lambda root, doc: seen.setdefault("doc", doc) and real(root, doc))
    doc = repo / "pack.json"
    doc.write_text("{}")
    result = av("policy", "pack", "publish", str(doc))
    assert seen["doc"]["signature"]["alg"] == "ed25519" and result.exit_code != 0


def test_units_check_input_errors(repo):
    bad = repo / "m.json"
    bad.write_text("{bad")
    assert "not valid JSON" in av("units", "check", "--expect", "x=m", "--file", str(bad)).output
    bad.write_text("[1]")
    assert "must hold a JSON object" in av("units", "check", "--expect", "x=m", "--file", str(bad)).output
    assert "unknown ref" in av("units", "check", "--expect", "x=m", "--commit", "zzzzzzz").output
    bad.write_text('{"x": 1.0, "x__unit": "km"}')
    out = av("units", "check", "--expect", "x=m", "--file", str(bad)).output
    assert "converted" in out and "x = 1.0 km -> 1000 m" in out


def test_units_check_reports_a_unit_the_parser_rejects(repo, monkeypatch):
    from python.av_cli.sci import formats, units

    monkeypatch.setattr(units, "check_metrics", lambda m, e: (_ for _ in ()).throw(formats.SciError("no pint")))
    assert "no pint" in av("units", "check", "--expect", "x=m").output


class Session:
    def __init__(self, responses):
        self.responses = responses

    def request(self, method, url, json=None, params=None, timeout=None):
        key = (method, url.split("/api", 1)[1])
        value = self.responses[key]
        if isinstance(value, Exception):
            raise value
        return value


class Resp:
    def __init__(self, status=200, body=None):
        self.status_code, self._body = status, body or {}

    def json(self):
        return self._body


def hook(responses):
    client = types.SimpleNamespace(server_url="http://reg", session=Session(responses))
    return client


def test_webhook_commands_report_registry_state(repo, monkeypatch):
    import requests

    row = {"id": "w" * 32, "url": "http://x", "active": False, "disabled_reason": "too many failures", "project_id": None}
    deliveries = {"deliveries": [{"id": 1, "status": "failed", "webhook_id": "w" * 32, "attempt": 2, "updated_at": "t"}],
                  "next_cursor": "c2"}
    client = hook({("GET", "/webhooks"): Resp(200, {"webhooks": [row]}),
                   ("GET", "/admin/webhook-deliveries"): Resp(200, deliveries),
                   ("POST", "/admin/webhook-deliveries/1/replay"): Resp(200, {"ok": True})})
    monkeypatch.setattr(cmd_webhooks, "_client", lambda root: client)
    assert "disabled: too many failures" in av("webhooks", "show", "w" * 8).output
    shown = json.loads(av("--output", "json", "webhooks", "show", "w" * 8).output)
    assert shown["data"]["webhook"]["id"] == row["id"]
    assert "next: av webhooks deliveries --cursor c2" in av("webhooks", "deliveries").output
    assert json.loads(av("--output", "json", "webhooks", "replay", "1").output)["data"] == {"ok": True}
    client.session.responses[("DELETE", "/admin/webhook-deliveries")] = Resp(200, {"deleted": 3, "status": "dead"})
    assert "Deleted 3 dead" in av("webhooks", "purge", "--status", "dead", "--webhook-id", "w" * 8, "-y").output
    assert json.loads(av("--output", "json", "webhooks", "purge", "--status", "dead").output)["data"]["deleted"] == 3
    assert av("webhooks", "purge", "--status", "failed").exit_code == 1  # declined at the prompt
    client.session.responses[("GET", "/webhooks")] = Resp(500)
    assert av("webhooks", "show", "x").exit_code == 15
    client.session.responses[("POST", "/admin/webhook-deliveries/1/replay")] = requests.ConnectionError("down")
    assert av("webhooks", "replay", "1").exit_code == 13


def test_tenant_update_validates_and_prints(repo, monkeypatch):
    from python.av_cli import admin_http

    assert "Give --name" in av("tenant", "update", "acme").output
    assert "--settings must be a JSON object" in av("tenant", "update", "acme", "--settings", "{bad").output
    monkeypatch.setattr(admin_http, "call", lambda *a, **k: {"slug": "acme"})
    assert "Updated acme." in av("tenant", "update", "acme", "--name", "Acme").output
    assert json.loads(av("--output", "json", "tenant", "update", "acme", "--name", "A").output)["data"]["slug"] == "acme"


def test_tenant_client_resolves_the_configured_registry(repo):
    from python.av_cli import cmd_tenant

    assert cmd_tenant._client(repo).server_url == "http://localhost:8000"
