# ruff: noqa: F811
"""Per-tenant entitlements: the pure rules, the live-server gates and the CLI."""
import json

import pytest
from click.testing import CliRunner
from test_server import client, db, protected_token, server_module  # noqa: F401

from python.av_cli import admin_http
from python.av_cli.main import cli
from python.av_server import entitlements as ent


def test_normalize_applies_plan_defaults_and_validates():
    assert ent.normalize({"plan": "team"}) == {"plan": "team", "seats": 5, "features": ["audit_export", "rsi"]}
    assert ent.normalize({"plan": "custom", "seats": 3, "features": ["sso", "sso"]}) == {
        "plan": "custom", "seats": 3, "features": ["sso"]}
    assert ent.normalize({})["plan"] == "custom"
    for bad in ({"plan": "gold"}, {"seats": -1}, {"seats": True}, {"features": "sso"}, {"features": [1]},
                {"features": ["telepathy"]}):
        with pytest.raises(ent.EntitlementError):
            ent.normalize(bad)


def test_allows_seat_limit_and_merge_rules():
    assert ent.allows(None, "sso") and ent.allows({}, "sso") and ent.seat_limit(None) == 0
    settings = ent.with_entitlements({"keep": 1}, {"plan": "community"})
    assert settings["keep"] == 1 and not ent.allows(settings, "sso") and ent.seat_limit(settings) == 0
    assert ent.allows(ent.with_entitlements(None, {"plan": "enterprise"}), "scim")
    assert ent.allows(ent.with_entitlements(None, {"features": ["sso"]}), "sso")
    assert ent.with_entitlements(settings, None) == {"keep": 1}
    assert ent.of({"entitlements": "junk"}) is None


def _tenant(db, slug="acme"):
    made = db.post("/api/tenants", json={"slug": slug, "name": slug.title()}).json()
    return made["id"]


def test_the_entitlement_routes_gate_sso_audit_export_and_seats(db):
    tid = _tenant(db)
    assert db.get(f"/api/tenants/{tid}/entitlements").json()["entitlements"] is None
    assert db.put(f"/api/tenants/{tid}/entitlements", json={"plan": "gold"}).status_code == 422
    assert db.put("/api/tenants/ghost/entitlements", json={"plan": "team"}).status_code == 404
    default = db.put("/api/tenants/default/entitlements", json={"plan": "community"})
    assert default.status_code == 200 and default.json()["entitlements"]["features"] == []
    denied = db.post("/api/sso-providers", json={"kind": "oidc", "name": "x", "config": {}})
    assert denied.status_code == 403 and "entitlement_denied" in denied.text
    assert db.get("/api/admin/audit/export").status_code == 403
    scim = db.post("/api/tokens", json={"name": "s", "scopes": ["scim"]})
    assert scim.status_code == 403 and "scim" in scim.text
    db.put("/api/tenants/default/entitlements", json={"plan": "custom", "seats": 1, "features": ["audit_export"]})
    assert db.get("/api/admin/audit/export").status_code == 200
    first = db.post("/api/users", json={"username": "u1"})
    assert first.status_code == 200
    again = db.post("/api/users", json={"username": "u1"})
    assert again.json()["status"] == "exists"
    full = db.post("/api/users", json={"username": "u2"})
    assert full.status_code == 403 and "seats" in full.text
    scim_user = db.post("/scim/v2/Users", json={"userName": "u3"})
    assert scim_user.status_code in (403, 401, 404)
    cleared = db.put("/api/tenants/default/entitlements", json={"plan": None})
    assert cleared.json()["entitlements"] is None
    assert db.post("/api/users", json={"username": "u2"}).status_code == 200


def test_the_cli_shows_sets_and_clears_entitlements(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    assert CliRunner().invoke(cli, ["init", "--mode", "local", "--yes", "--no-repl"]).exit_code == 0
    calls, state = [], {"entitlements": None}

    def fake_call(repo_root, command, method, path, *, json_body=None, params=None, missing=""):
        calls.append((method, path, json_body))
        if method == "PUT":
            state["entitlements"] = None if json_body.get("plan", 1) is None else ent.normalize(json_body)
        return {"tenant_id": "t", "slug": "acme", "entitlements": state["entitlements"]}

    monkeypatch.setattr(admin_http, "call", fake_call)

    def av(*args):
        return CliRunner().invoke(cli, list(args))

    assert "unrestricted" in av("tenant", "entitlements", "show", "acme").output
    assert av("tenant", "entitlements", "set", "acme", "--plan", "team", "--seats", "5", "--feature", "sso").exit_code == 0
    assert calls[-1] == ("PUT", "/api/tenants/acme/entitlements", {"plan": "team", "seats": 5, "features": ["sso"]})
    assert "plan=team seats=5 features=sso" in av("tenant", "entitlements", "show", "acme").output
    assert json.loads(av("--output", "json", "tenant", "entitlements", "set", "acme", "--plan", "enterprise").output)["data"]["slug"] == "acme"
    assert av("tenant", "entitlements", "set", "acme", "--plan", "custom", "--seats", "0").exit_code == 0
    assert "seats=unlimited features=none" in av("tenant", "entitlements", "show", "acme").output
    assert av("tenant", "entitlements", "set", "acme", "--clear").exit_code == 0 and calls[-1][2] == {"plan": None}
    assert json.loads(av("--output", "json", "tenant", "entitlements", "show", "acme").output)["data"]["entitlements"] is None
    assert av("tenant", "entitlements", "set", "acme").exit_code == 15
    assert av("tenant", "entitlements", "set", "acme", "--clear", "--plan", "team").exit_code == 15
