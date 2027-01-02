"""`av idp add`, `av role *` and `av audit list/export/verify` against a scripted registry session."""
import json

import pytest
import requests
from click.testing import CliRunner

from python.av_engine import client as client_mod
from python.av_areas.governance import rules as audit_chain_verify
from python.av_cli.main import cli


class Resp:
    def __init__(self, status=200, body=None, content=b""):
        self.status_code, self._body = status, body
        self.text = json.dumps(body) if body is not None else ""
        self.content = content or self.text.encode()

    def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body


def av(*args):
    return CliRunner().invoke(cli, list(args))


def data(result):
    assert result.exit_code == 0, result.output
    return json.loads(result.output)["data"]


@pytest.fixture
def registry(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    monkeypatch.setattr(client_mod.VaultClient, "server_available", lambda self: False)
    assert av("init", "--mode", "local", "--yes", "--no-repl").exit_code == 0
    calls = []
    routes = {}

    def request(self, method, url, **kw):
        calls.append((method, url, kw))
        for (m, suffix), reply in routes.items():
            if m == method and url.endswith(suffix):
                if isinstance(reply, Exception):
                    raise reply
                return reply
        raise AssertionError(f"unrouted {method} {url}")

    monkeypatch.setattr(requests.Session, "request", request)
    return routes, calls, tmp_path


def test_idp_add_variants(registry):
    routes, calls, root = registry
    routes[("POST", "/api/sso-providers")] = Resp(200, {"id": "p1"})
    ok = av("idp", "add", "corp", "--kind", "oidc", "--issuer", "http://i", "--client-id", "cid", "--client-secret", "s",
            "--jit", "--group-role", "Eng=maintainer", "--group-role", "Ops=viewer", "--config-json", '{"extra": 1}', "--disabled")
    assert ok.exit_code == 0 and "Created SSO provider 'corp' (p1, kind=oidc)" in ok.output
    body = calls[-1][2]["json"]
    assert body["enabled"] is False and body["config"]["group_role_map"] == {"Eng": "maintainer", "Ops": "viewer"}
    assert body["config"]["client_secret"] == "s" and body["config"]["extra"] == 1 and body["config"]["jit_provisioning"] is True
    metadata = root / "meta.xml"
    metadata.write_text("<xml/>")
    assert data(av("--output", "json", "idp", "add", "sam", "--kind", "saml", "--idp-metadata-file", str(metadata)))["id"] == "p1"
    assert calls[-1][2]["json"]["config"]["idp_metadata_xml"] == "<xml/>"
    av("idp", "add", "sam2", "--kind", "saml", "--idp-metadata-url", "http://m")
    assert calls[-1][2]["json"]["config"]["idp_metadata_url"] == "http://m"


def test_idp_add_errors(registry):
    routes, calls, root = registry
    assert av("idp", "add", "x", "--kind", "oidc").exit_code == 15
    assert av("idp", "add", "x", "--kind", "saml").exit_code == 15
    assert av("idp", "add", "x", "--kind", "oidc", "--issuer", "i", "--client-id", "c", "--config-json", "{bad").exit_code == 15
    args = ["idp", "add", "x", "--kind", "oidc", "--issuer", "i", "--client-id", "c"]
    for reply, code in [(ConnectionError("x"), 13), (Resp(403, {}), 20), (Resp(422, {"detail": "bad issuer"}), 15), (Resp(500, {"e": 1}), 15)]:
        routes[("POST", "/api/sso-providers")] = reply
        assert av(*args).exit_code == code
    routes[("POST", "/api/sso-providers")] = Resp(422, {"detail": "bad issuer"})
    assert "bad issuer" in av(*args).output


def test_role_commands(registry):
    routes, calls, root = registry
    routes[("GET", "/api/roles")] = Resp(200, {"roles": [{"name": "admin", "builtin": True, "permissions": ["a", "b"]},
                                                      {"name": "mine", "builtin": False, "permissions": ["c"]}]})
    text = av("role", "list").output
    assert "admin" in text and "[builtin]" in text and "[custom]" in text
    assert len(data(av("--output", "json", "role", "list"))["roles"]) == 2
    routes[("POST", "/api/role-bindings")] = Resp(200, {"id": "b1"})
    assert "Granted 'admin' to user 'dee'" in av("role", "grant", "user", "dee", "admin", "--project", "p").output
    assert calls[-1][2]["json"]["scope_type"] == "project" and calls[-1][2]["json"]["scope_id"] == "p"
    assert data(av("--output", "json", "role", "grant", "group", "g", "admin"))["id"] == "b1"
    assert "scope_type" not in calls[-1][2]["json"]
    routes[("GET", "/api/role-bindings")] = Resp(200, {"bindings": [
        {"id": "b1", "subject_type": "user", "subject_id": "dee", "role_id": "admin", "scope_type": "project", "scope_id": "p"},
        {"id": "b2", "subject_type": "group", "subject_id": "g", "role_id": "viewer", "scope_type": "tenant", "scope_id": None}]})
    listing = av("role", "bindings", "--subject", "dee").output
    assert "user:dee -> admin (project p)" in listing and "group:g -> viewer" in listing and calls[-1][2]["params"] == {"subject_id": "dee"}
    assert len(data(av("--output", "json", "role", "bindings"))["bindings"]) == 2
    routes[("POST", "/api/role-bindings/b1/revoke")] = Resp(200, {})
    assert "Binding 'b1' revoked" in av("role", "revoke", "b1").output
    assert data(av("--output", "json", "role", "revoke", "b1")) == {"id": "b1", "revoked": True}
    routes[("GET", "/api/roles/admin")] = Resp(200, {"name": "admin", "builtin": True, "permissions": ["a"]})
    assert "admin [builtin]: a" in av("role", "show", "admin").output
    assert data(av("--output", "json", "role", "show", "admin"))["name"] == "admin"
    routes[("POST", "/api/roles")] = Resp(200, {"id": "r1", "status": "created"})
    assert "Role 'qa' created (r1)" in av("role", "create", "qa", "--scope", "run:read", "--description", "d").output
    assert calls[-1][2]["json"] == {"name": "qa", "permissions": ["run:read"], "description": "d"}
    assert data(av("--output", "json", "role", "create", "qa2", "--scope", "x"))["id"] == "r1"


def test_role_failures(registry):
    routes, calls, root = registry
    cases = {
        ("GET", "/api/roles"): ["role", "list"], ("POST", "/api/role-bindings"): ["role", "grant", "user", "d", "r"],
        ("GET", "/api/role-bindings"): ["role", "bindings"], ("POST", "/api/role-bindings/b/revoke"): ["role", "revoke", "b"],
    }
    for key, args in cases.items():
        routes.clear()
        routes[key] = ConnectionError("down")
        assert av(*args).exit_code == 13
        routes[key] = Resp(500, {"e": 1})
        assert av(*args).exit_code == 15
    routes.clear()
    routes[("POST", "/api/role-bindings")] = Resp(403, {})
    assert av("role", "grant", "user", "d", "r").exit_code == 20
    routes[("POST", "/api/role-bindings/b/revoke")] = Resp(404, {})
    assert "No such binding 'b'" in av("role", "revoke", "b").output
    routes[("GET", "/api/roles/zz")] = Resp(404, {})
    assert "No such role 'zz'" in av("role", "show", "zz").output
    routes[("GET", "/api/roles/zz")] = Resp(403, {"detail": "tenant_denied"})
    assert av("role", "show", "zz").exit_code == 22
    routes[("GET", "/api/roles/zz")] = Resp(403, None)
    assert av("role", "show", "zz").exit_code == 20
    routes[("GET", "/api/roles/zz")] = ConnectionError("x")
    assert av("role", "show", "zz").exit_code == 13


def test_audit_list_and_export(registry):
    routes, calls, root = registry
    entries = [{"ts": "2026-01-01T10:00:00", "username": "dee", "action": "commit.push", "status_code": 201, "project_id": "p", "details": {"k": 1}},
               {"ts": "2026-01-01T10:01:00", "action": "ref.update", "details": None}]
    routes[("GET", "/api/admin/audit")] = Resp(200, {"entries": entries, "total": 5, "next_cursor": "abc"})
    text = av("audit", "list", "--action", "commit.push", "--outcome", "ok", "--status-code", "201", "--limit", "2").output
    assert "dee" in text and "→ 201" in text and '"k": 1' in text and "(2 of 5;" in text and "next: av audit list --cursor abc" in text
    assert calls[-1][2]["params"]["status_code"] == 201 and calls[-1][2]["params"]["offset"] == 0
    as_json = data(av("--output", "json", "audit", "list", "--limit", "2", "--cursor", "abc", "--since", "a", "--until", "b", "--username", "u", "--project", "p", "--action-prefix", "c."))
    assert as_json["next_offset"] == 2 and as_json["next_cursor"] == "abc" and calls[-1][2]["params"]["cursor"] == "abc"
    routes[("GET", "/api/admin/audit")] = Resp(200, {"entries": []})
    assert "No matching audit entries" in av("audit", "list").output
    routes[("GET", "/api/admin/audit")] = ConnectionError("x")
    assert av("audit", "list").exit_code == 13

    routes[("GET", "/api/admin/audit/export")] = Resp(200, None, content=b'{"id":1}\n')
    assert av("audit", "export").output == '{"id":1}\n'
    out = root / "audit.jsonl"
    assert "Wrote 9 byte(s)" in av("audit", "export", "--out", str(out), "--format", "csv").output and out.read_bytes() == b'{"id":1}\n'
    assert data(av("--output", "json", "audit", "export", "--out", str(out)))["bytes"] == 9
    assert data(av("--output", "json", "audit", "export"))["content"] == '{"id":1}\n'
    routes[("GET", "/api/admin/audit/export")] = Resp(500, {"e": 1})
    assert av("audit", "export").exit_code == 15
    routes[("GET", "/api/admin/audit/export")] = ConnectionError("x")
    assert av("audit", "export").exit_code == 13


def verify_body(ok=True, failed=0):
    return {"ok": ok, "checked": 4, "last_id": 4, "broken_at_id": 3, "signature_checks": {"verified": 2, "failed": failed, "absent": 1}}


def test_audit_verify_online(registry):
    routes, calls, root = registry
    routes[("GET", "/api/admin/audit/verify")] = Resp(200, verify_body())
    text = av("audit", "verify").output
    assert "Chain intact — 4 row(s)" in text and "Signatures: 2 verified, 0 FAILED, 1 unsigned." in text
    assert data(av("--output", "json", "audit", "verify", "--since-id", "2"))["ok"] is True and calls[-1][2]["params"] == {"since_id": 2}
    routes[("GET", "/api/admin/audit/verify")] = Resp(200, verify_body(ok=False))
    broken = av("audit", "verify")
    assert broken.exit_code == 15 and "Chain broken at audit_log.id=3" in broken.output
    routes[("GET", "/api/admin/audit/verify")] = Resp(200, verify_body(failed=1))
    assert av("audit", "verify").exit_code == 15
    routes[("GET", "/api/admin/audit/verify")] = Resp(500, {})
    assert av("audit", "verify").exit_code == 15
    routes[("GET", "/api/admin/audit/verify")] = ConnectionError("x")
    assert av("audit", "verify").exit_code == 13
    assert av("audit", "verify", "--expect-last-hash", "h").exit_code == 2


def test_audit_verify_offline(registry, monkeypatch):
    routes, calls, root = registry
    export = root / "export.jsonl"
    export.write_text('{"id": 1}\n\n{"id": 2}\n', encoding="utf-8")
    routes[("GET", "/api/admin/audit/public-key")] = Resp(200, {"public_key": "ab"})
    seen = {}

    def fake_verify(rows, key, expect):
        seen.update(rows=len(rows), key=key, expect=expect)
        return fake_verify.result

    monkeypatch.setattr(audit_chain_verify, "verify_export", fake_verify)
    fake_verify.result = {"ok": True, "checked": 2, "signature_checks": {"verified": 1, "failed": 0, "absent": 1}}
    text = av("audit", "verify", "--export", str(export)).output
    assert "Chain intact (offline, 2 row(s)" in text and "Signatures: 1 verified" in text and seen == {"rows": 2, "key": "ab", "expect": None}
    routes[("GET", "/api/admin/audit/public-key")] = ConnectionError("x")
    av("audit", "verify", "--export", str(export), "--expect-last-hash", "h")
    assert seen["key"] is None and seen["expect"] == "h"
    av("audit", "verify", "--export", str(export), "--public-key", "ff")
    assert seen["key"] == "ff"
    fake_verify.result = {"ok": False, "head_mismatch": True, "last_hash": "x", "checked": 2, "signature_checks": {"verified": 0, "failed": 0, "absent": 0}}
    assert av("audit", "verify", "--export", str(export), "--expect-last-hash", "h").exit_code == 15
    assert av("--output", "json", "audit", "verify", "--export", str(export), "--expect-last-hash", "h").exit_code == 15
    fake_verify.result = {"ok": False, "broken_at_id": 2, "checked": 1, "signature_checks": {"verified": 0, "failed": 0, "absent": 0}}
    assert "Chain broken at audit_log.id=2" in av("audit", "verify", "--export", str(export)).output
    assert av("audit", "verify", "--export", str(export)).exit_code == 15
    fake_verify.result = {"ok": True, "checked": 2, "signature_checks": {"verified": 0, "failed": 2, "absent": 0}}
    assert av("audit", "verify", "--export", str(export)).exit_code == 15
    fake_verify.result = {"ok": True, "checked": 2, "signature_checks": {"verified": 1, "failed": 0, "absent": 0}}
    assert data(av("--output", "json", "audit", "verify", "--export", str(export)))["ok"] is True


def _anchor_server(monkeypatch, rows, min_id=1):
    """A registry whose audit rows are `rows` {id: chain_hash}; the head is the highest id."""
    def request(self, method, url, **kw):
        if url.endswith("/api/admin/audit/verify"):
            return Resp(200, verify_body())
        assert url.endswith("/api/admin/audit/anchor")
        at = (kw.get("params") or {}).get("at_id", 0)
        pick = at or (max(rows) if rows else None)
        found = pick in rows
        return Resp(200, {"id": pick if found else None, "chain_hash": rows.get(pick), "min_id": min_id if rows else None})

    monkeypatch.setattr(requests.Session, "request", request)


def test_audit_anchor_appends_the_head_and_verify_detects_a_rewritten_or_deleted_row(registry, monkeypatch):
    routes, calls, root = registry
    anchors = root / "anchors.jsonl"
    rows = {1: "h1", 2: "h2"}
    _anchor_server(monkeypatch, rows)
    assert "Anchored audit row 2" in av("audit", "anchor", str(anchors)).output
    rows[3] = "h3"
    entry = data(av("--output", "json", "audit", "anchor", str(anchors)))
    assert entry["id"] == 3 and len(anchors.read_text().splitlines()) == 2
    routes[("GET", "/api/admin/audit/verify")] = Resp(200, verify_body())
    ok = data(av("--output", "json", "audit", "verify", "--anchors", str(anchors)))
    assert ok["ok"] is True and ok["anchors"] == {"checked": 2, "verified": 2, "pruned": 0, "mismatched": []}
    assert "Anchors: 2 verified, 0 pruned" in av("audit", "verify", "--anchors", str(anchors)).output
    rows[2] = "forged"
    forged = av("audit", "verify", "--anchors", str(anchors))
    assert forged.exit_code == 15 and "ids 2" in forged.output
    forged_json = av("--output", "json", "audit", "verify", "--anchors", str(anchors))
    assert forged_json.exit_code == 15 and json.loads(forged_json.output)["data"]["anchors"]["mismatched"][0]["id"] == 2
    refused = av("audit", "anchor", str(anchors))
    assert refused.exit_code == 15 and "no longer match" in refused.output
    del rows[3]
    assert av("audit", "verify", "--anchors", str(anchors)).exit_code == 15


def test_audit_anchors_treat_rows_below_the_retention_floor_as_pruned(registry, monkeypatch):
    routes, calls, root = registry
    anchors = root / "a.jsonl"
    anchors.write_text('{"id": 1, "chain_hash": "old"}\n\n{"id": 5, "chain_hash": "h5"}\n')
    _anchor_server(monkeypatch, {5: "h5", 6: "h6"}, min_id=5)
    routes[("GET", "/api/admin/audit/verify")] = Resp(200, verify_body())
    result = data(av("--output", "json", "audit", "verify", "--anchors", str(anchors)))
    assert result["anchors"]["pruned"] == 1 and result["anchors"]["verified"] == 1 and result["ok"] is True


def test_audit_anchor_failure_paths(registry, monkeypatch):
    routes, calls, root = registry
    target = root / "x.jsonl"
    routes[("GET", "/api/admin/audit/anchor")] = ConnectionError("down")
    assert av("audit", "anchor", str(target)).exit_code == 13
    routes[("GET", "/api/admin/audit/anchor")] = Resp(500, {})
    assert av("audit", "anchor", str(target)).exit_code == 15
    routes[("GET", "/api/admin/audit/anchor")] = Resp(200, {"id": None, "chain_hash": None, "min_id": None})
    assert "empty" in av("audit", "anchor", str(target)).output
    target.write_text('{"id": 1, "chain_hash": "h"}\n')
    routes[("GET", "/api/admin/audit/verify")] = Resp(200, verify_body())
    routes[("GET", "/api/admin/audit/anchor")] = Resp(500, {})
    assert av("audit", "verify", "--anchors", str(target)).exit_code == 15
