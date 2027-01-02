"""Comments, mentions and the activity feed; alerts and the weekly report; company rules."""
# ruff: noqa: F811 -- pytest fixtures imported from other test modules
import io
import json
import zipfile

from click.testing import CliRunner

from test_accounts import api, bearer, deliver, inbox, sql  # noqa: F401
from test_server import _make_commit, client, db, server_module, tenancy_enforced  # noqa: F401
from test_trash import P, av, push, repo  # noqa: F401
from test_trial_and_jobs import cloud, member, on_clock  # noqa: F401
from python.av_areas.governance.server.routes import compliance  # noqa: E402,F401
from python.av_server import collab  # noqa: E402,F401
from python.av_areas.governance.service.pack import verify_pack  # noqa: E402
from python.av_cli.main import cli  # noqa: E402
from python.av_server import alerts, org_rules, public_pages  # noqa: E402


def commit(db, seed, metrics=None, parent=None):
    body = _make_commit(seed, project_id=P, project_name="demo", metrics=metrics or {},
                        parents=[parent] if parent else [])
    assert db.post("/api/commits", json=body).status_code == 201
    return body["hash"]


def add(db, kind, target, text="looks good"):
    return db.post("/api/comments", json={"target_kind": kind, "target_id": target, "body": text})


def user(name):
    sql("INSERT INTO users (id, tenant_id, username, status, created_at) VALUES "
        f"('u-{name}', '00000000-0000-0000-0000-000000000001', '{name}', 'active', now())")


def test_comments_mentions_and_the_feed(db):
    user("ada")
    one = commit(db, "one")
    made = add(db, "commit", one[:10], "check this @ada and @nobody, mail me@example.org <b>x</b>").json()
    assert made["target_id"] == one and made["project_id"] == P and "<b>x</b>" in made["body"]
    assert sql("SELECT username FROM mentions")[0][0] == "ada" and len(sql("SELECT 1 FROM mentions")) == 1
    assert add(db, "commit", "zz").status_code == 422
    assert add(db, "commit", "0" * 64).status_code == 404
    assert add(db, "thing", one).status_code == 422
    assert add(db, "commit", one, "  ").status_code == 422
    assert add(db, "commit", one, "x" * 5001).status_code == 422
    assert add(db, "run", "none").status_code == 404
    assert add(db, "promotion", "abc").status_code == 422
    assert add(db, "promotion", "999999").status_code == 404
    run = db.post("/api/runs", json={"name": "r", "project_id": P}).json()
    assert add(db, "run", run["id"]).status_code == 200
    listed = db.get(f"/api/comments?target_id={one[:8]}&target_kind=commit").json()
    assert [c["id"] for c in listed] == [made["id"]]
    assert db.post(f"/api/comments/{made['id']}/resolve").json()["resolved"] is True
    assert db.post("/api/comments/none/resolve").status_code == 404
    assert db.get(f"/api/comments?project_id={P}&target_kind=commit").json() == []
    assert len(db.get(f"/api/comments?project_id={P}&include_resolved=true").json()) == 2
    feed = db.get(f"/api/activity?project_id={P}").json()
    assert {"comment", "commit", "run"} <= {item["kind"] for item in feed}
    assert feed == sorted(feed, key=lambda item: item["ts"], reverse=True)
    assert db.get("/api/mentions").json() == []  # the caller is not ada
    assert db.post("/api/mentions/seen").json() == {"seen": 0}


def rules(db):
    return db.get("/api/alerts").json()


def test_alerts_go_out_by_mail_and_chat(db, inbox, monkeypatch):
    import requests

    posted = []

    class Answer:
        status_code = 200

    monkeypatch.setattr(requests, "post", lambda url, data=None, **kw: posted.append((url, data)) or Answer())
    mail = {"kind": "failed_run", "channel": "email", "target": "ops@example.org", "project_id": P}
    assert db.post("/api/alerts", json=mail).json()["target"] == "o***@example.org"
    chat = {"kind": "metric_change", "channel": "slack", "target": "https://hooks.example/x",
            "config": {"metric": "loss", "percent": 10, "direction": "up"}, "project_id": P}
    assert db.post("/api/alerts", json=chat).json()["target"] == "slack incoming webhook"
    assert db.get("/api/webhooks").json()["webhooks"] == []  # the alert's hook is not listed
    for bad in ({**mail, "kind": "x"}, {**mail, "target": "no-mail"}, {**chat, "target": "http://plain"},
                {**chat, "config": {}}, {**mail, "kind": "storage", "config": {"percent": 0}}):
        assert db.post("/api/alerts", json=bad).status_code == 422, bad

    run = db.post("/api/runs", json={"name": "r", "project_id": P}).json()
    db.post(f"/api/runs/{run['id']}/fail")
    deliver(db)
    assert "failed in project" in inbox.messages[-1][1]
    one = commit(db, "one", {"loss": 1.0})
    two = commit(db, "two", {"loss": 1.05}, one)  # under the threshold
    commit(db, "three", {"loss": 0.5}, two)  # the wrong direction
    commit(db, "four", {"other": 1}, one)
    assert posted == []
    commit(db, "five", {"loss": 2.0}, one)
    db.portal.call(server_module.process_due_webhook_deliveries)
    assert posted and posted[-1][0] == "https://hooks.example/x"
    assert "loss moved from 1.0 to 2.0" in json.loads(posted[-1][1])["text"]

    ident = rules(db)[1]["id"]
    assert db.post(f"/api/alerts/{ident}/test").status_code == 200
    db.portal.call(server_module.process_due_webhook_deliveries)
    assert "test alert" in json.loads(posted[-1][1])["text"]
    assert db.delete(f"/api/alerts/{ident}").status_code == 200
    assert db.delete(f"/api/alerts/{ident}").status_code == 404
    assert [r["channel"] for r in rules(db)] == ["email"]


def test_budget_storage_and_the_weekly_report(db, inbox, monkeypatch):
    for kind in ("budget", "storage", "weekly_report"):
        assert db.post("/api/alerts", json={"kind": kind, "channel": "email", "target": "a@example.org"}).status_code == 200
    commit(db, "one")
    budget = db.post("/api/budgets", json={"project_id": P, "scope": "run", "scope_ref": "x", "step_limit": 1}).json()
    ident = budget["id"]
    db.post(f"/api/budgets/{ident}/consume", json={"steps": 5})
    db.post(f"/api/budgets/{ident}/consume", json={"steps": 5})  # quiet for an hour
    assert on_clock(db, alerts.weekly_report, days=0) == 1
    assert on_clock(db, alerts.weekly_report, days=1) == 0
    assert on_clock(db, alerts.check_storage) == 0  # no limit on a self-hosted server
    deliver(db)
    texts = [m for _, m in inbox.messages]
    assert sum("is used up" in m for m in texts) == 1
    assert any("Commits: 1" in m for m in texts)

    async def limited(session, tenant_id, platform_role=None, now=None):
        from python.av_server.plan_state import State

        return State("pro", "subscription", "active", 1, 100)

    monkeypatch.setattr(alerts.plan_state, "compute", limited)

    async def used(session, tenant_id):
        return 90

    monkeypatch.setattr(alerts.usage, "used", used)
    assert on_clock(db, alerts.check_storage) == 1
    assert on_clock(db, alerts.check_storage) == 0


def test_company_rules_only_tighten(db):
    one = commit(db, "one", {"loss": 1.0})
    assert db.put(f"/api/refs/{P}/main", json={"commit_hash": one}).status_code == 200
    body = {"rules": {"promotion": [{"metric": "loss", "operator": "<", "baseline": "previous"}],
                      "require_review": True}}
    assert db.put("/api/org-rules", json=body).json()["rules"]["branches"] == ["main"]
    worse = commit(db, "worse", {"loss": 2.0}, one)
    refused = db.put(f"/api/refs/{P}/main", json={"commit_hash": worse})
    assert refused.status_code == 403 and refused.json()["detail"]["error"] == "policy_denied"
    silent = commit(db, "silent", {}, one)
    assert "needs the metric" in db.put(f"/api/refs/{P}/main", json={"commit_hash": silent}).json()["detail"]["reason"]
    assert db.put(f"/api/refs/{P}/experiment", json={"commit_hash": worse}).status_code == 200
    better = commit(db, "better", {"loss": 0.5}, one)
    assert db.put(f"/api/refs/{P}/main", json={"commit_hash": better}).status_code == 200
    for bad in ({"x": 1}, {"branches": []}, {"promotion": "no"}, {"promotion": [{"metric": "a"}]}, "no"):
        assert db.put("/api/org-rules", json={"rules": bad}).status_code == 422, bad
    assert db.delete("/api/org-rules").status_code == 200 and db.get("/api/org-rules").json() == {"rules": None}
    assert db.put(f"/api/refs/{P}/main", json={"commit_hash": worse}).status_code == 200
    merged = org_rules.stricter_improver_policy({"require_canaries": True},
                                                {"require_review": True, "branches": ["main"]}, "main")
    assert merged == {"require_canaries": True, "require_review": True}
    assert org_rules.stricter_improver_policy(None, {"branches": ["main"]}, "main") is None
    assert org_rules.stricter_improver_policy(None, {"require_review": True, "branches": ["x"]}, "main") is None


def test_plans_decide_who_gets_what(cloud, inbox):
    tokens = member(cloud, "boss@example.org")
    space = tokens["workspace"]

    def plan(name):
        sql("DELETE FROM licenses")
        sql("INSERT INTO licenses (id, tenant_id, license_id, firm, plan, users, key_text, starts_at, ends_at) VALUES "
            f"('l', '{space}', 'x', 'f', '{name}', 3, 'manual', now() - interval '1 day', now() + interval '1 year')")
        __import__("python.av_server.plan_state", fromlist=["forget"]).forget()

    call = lambda method, path, **kw: getattr(cloud, method)(path, headers=bearer(tokens), **kw)  # noqa: E731
    plan("pro")
    assert call("get", "/api/comments").json()["detail"]["reason"] == "not_in_plan"
    assert call("get", "/api/activity").status_code == 403
    assert call("put", "/api/org-rules", json={"rules": {}}).status_code == 403
    mail = {"kind": "failed_run", "channel": "email", "target": "boss@example.org"}
    assert call("post", "/api/alerts", json=mail).status_code == 200
    assert call("post", "/api/alerts", json={**mail, "target": "stranger@example.net"}).status_code == 422
    assert call("post", "/api/alerts", json={**mail, "kind": "weekly_report"}).status_code == 403
    assert call("post", "/api/alerts", json={"kind": "failed_run", "channel": "teams",
                                             "target": "https://127.0.0.1/x"}).status_code == 422
    plan("enterprise")
    assert call("get", "/api/comments").json() == []
    assert call("put", "/api/org-rules", json={"rules": {"require_review": True}}).status_code == 200


# --- the command line -----------------------------------------------------------------------------

def test_the_commands(db, repo, monkeypatch):
    one = commit(db, "one", {"loss": 1.0})
    made = av("comment", "add", one, "hello")["data"]
    assert av("comment", "list")["data"]["comments"][0]["body"] == "hello"
    assert "hello" in CliRunner().invoke(cli, ["comment", "list", one]).output
    av("comment", "resolve", made["id"])
    assert "No comments." in CliRunner().invoke(cli, ["comment", "list"]).output
    assert "(resolved)" in CliRunner().invoke(cli, ["comment", "list", "--resolved"]).output
    shown = CliRunner().invoke(cli, ["comment", "feed"]).output
    assert "hello" in shown and "commit one" in shown
    av("comment", "add", "f" * 64, "x", code=15)

    av("alerts", "add", "failed_run", "--channel", "slack", code=15)
    monkeypatch.setenv("AV_ALERT_URL", "https://hooks.example/y")
    rule = av("alerts", "add", "failed_run", "--channel", "slack")["data"]
    monkeypatch.delenv("AV_ALERT_URL")
    av("alerts", "add", "storage", "--channel", "email", "--target", "a@example.org", "--percent", "90")
    CliRunner().invoke(cli, ["alerts", "add", "metric_change", "--channel", "email", "--metric", "loss"],
                       input="a@example.org\n")
    listed = CliRunner().invoke(cli, ["alerts", "list"]).output
    assert "storage" in listed and "metric_change" in listed
    av("alerts", "test", rule["id"])
    av("alerts", "remove", rule["id"])
    av("alerts", "remove", rule["id"], code=15)

    assert "No company rules." in CliRunner().invoke(cli, ["policy", "company", "show"]).output
    av("policy", "company", "set", "--rule", "loss < previous", "--rule", "acc >= 0.9", "--require-review",
       "--branch", "main")
    assert av("policy", "company", "show")["data"]["rules"]["promotion"][1]["baseline"] == 0.9
    assert "loss" in CliRunner().invoke(cli, ["policy", "company", "show"]).output
    av("policy", "company", "set", "--rule", "nonsense", code=15)
    worse = commit(db, "worse", {"loss": 5.0}, one)
    db.put(f"/api/refs/{P}/main", json={"commit_hash": one})
    assert db.put(f"/api/refs/{P}/main", json={"commit_hash": worse}).status_code == 403
    av("policy", "company", "clear")


def test_a_rule_that_cannot_be_queued_does_not_break_the_change(db, monkeypatch):
    db.post("/api/alerts", json={"kind": "failed_run", "channel": "email", "target": "a@example.org"})

    async def broken(*args, **kwargs):
        raise RuntimeError("outbox down")

    monkeypatch.setattr(alerts, "_deliver", broken)
    run = db.post("/api/runs", json={"name": "r", "project_id": P}).json()
    answer = db.post(f"/api/runs/{run['id']}/fail")
    assert answer.status_code == 200


# --- the evidence pack ------------------------------------------------------------------------------

def test_the_evidence_pack(db, repo, monkeypatch, tmp_path):
    monkeypatch.delenv("AV_AUDIT_SIGNING_KEY_PATH", raising=False)
    refused = db.post("/api/compliance/export")
    assert refused.status_code == 409 and "signing_not_configured" in refused.json()["detail"]
    av("compliance", "export", code=15)
    monkeypatch.setenv("AV_AUDIT_SIGNING_KEY_PATH", str(tmp_path / "audit.key"))
    user("ada")
    one = commit(db, "one", {"loss": 1.0})
    run = db.post("/api/runs", json={"name": "r", "project_id": P}).json()
    db.post(f"/api/runs/{run['id']}/complete")
    add(db, "commit", one)
    assert db.post(f"/api/holds/{P}", json={"reason": "case 7"}).status_code == 201

    out = tmp_path / "pack.zip"
    made = av("compliance", "export", "-o", str(out))["data"]
    assert made["audit_entries"] >= 2 and out.exists()
    checked = av("compliance", "verify", str(out))["data"]
    assert checked["key_checked"] is False and "compare it" in \
        CliRunner().invoke(cli, ["compliance", "verify", str(out)]).output
    assert av("compliance", "verify", str(out), "--public-key", checked["public_key"].upper())["data"]["key_checked"]
    av("compliance", "verify", str(out), "--public-key", "0" * 64, code=15)

    with zipfile.ZipFile(out) as archive:
        summary = json.loads(archive.read("summary.json"))
        assert summary["audit_chain_ok"] and "not a certification" in summary["statement"]
        assert one in archive.read("lineage.json").decode()
        assert summary["counts"]["holds"] == 1 and "case 7" in archive.read("holds.json").decode()
        assert json.loads(archive.read("migrations.json")) == []
        assert "ada" in archive.read("access.json").decode() and "hash" not in archive.read("access.json").decode()

    data = out.read_bytes()
    for position in (0, 40, len(data) // 2, len(data) - 300, len(data) - 210, len(data) - 100, len(data) - 1):
        changed = bytearray(data)
        changed[position] ^= 1
        assert verify_pack(bytes(changed))["ok"] is False, position
    upper = data[:-128] + data[-128:].upper()
    assert verify_pack(upper)["ok"] is False and verify_pack(b"PK nothing")["ok"] is False

    # a row altered in the database is named, and the pack says so
    sql("UPDATE audit_log SET action = 'tampered' WHERE id = (SELECT max(id) FROM audit_log)")
    bad = db.post("/api/compliance/export").content
    assert "audit chain is broken" in verify_pack(bad)["reason"]
    with zipfile.ZipFile(io.BytesIO(bad)) as archive:
        assert json.loads(archive.read("summary.json"))["audit_chain_ok"] is False


def test_only_enterprise_admins_export(cloud, inbox):
    tokens = member(cloud, "boss@example.org")
    refused = cloud.post("/api/compliance/export", headers=bearer(tokens))
    assert refused.status_code == 403


# --- the public page ----------------------------------------------------------------------------------

def test_the_public_page_shows_lineage_only_and_can_be_withdrawn(db, repo, monkeypatch):
    one = commit(db, "one", {"loss": 1.5, "note": "secret text"})
    two = commit(db, "two", {"loss": 0.5}, one)
    db.put(f"/api/refs/{P}/main", json={"commit_hash": two})
    assert "goes live" in db.post("/api/public-pages", json={"project_id": P}).json()["detail"]
    monkeypatch.setattr(public_pages, "enabled", lambda: True)
    assert db.post("/api/public-pages", json={"project_id": "nope"}).status_code == 404
    made = db.post("/api/public-pages", json={"project_id": P}).json()
    assert "path" in made, made
    path = made["path"]
    shown = db.get(path)
    assert "0.5" in shown.text and two[:12] in shown.text and "No files are shared" in shown.text
    assert "secret text" not in shown.text and "commit two" not in shown.text
    assert "default-src 'none'" in shown.headers["content-security-policy"]
    data = db.get(path + "?format=json").json()
    assert [c["commit"] for c in data["lineage"]] == [two[:12], one[:12]] and data["lineage"][1]["metrics"] == {"loss": 1.5}
    assert ">0.5<" in db.get(path + "/badge.svg?metric=loss").text
    assert "versions" in db.get(path + "/badge.svg").text
    for _ in range(7):
        assert db.post(path + "/report").status_code == 200
    assert len(sql("SELECT 1 FROM audit_log WHERE action = 'public_page.report'")) == 5
    assert db.get("/api/public-pages").json()[0]["reports"] == 7
    assert db.get("/api/platform/public-pages").json()[0]["id"] == made["id"]
    assert db.delete("/api/platform/public-pages/none").status_code == 404
    assert db.delete(f"/api/platform/public-pages/{made['id']}").json()["published"] is False
    assert db.get(path).status_code == 404 and db.delete(f"/api/public-pages/{P}").status_code == 404
    assert db.post("/api/public-pages", json={"project_id": P}).json()["path"] == path
    assert db.delete(f"/api/public-pages/{P}").status_code == 200
    assert db.get(path + "/badge.svg").status_code == 404

    av("page", "publish", code=15)
    assert "Publish?" in CliRunner().invoke(cli, ["page", "publish"], input="n\n").output
    assert av("page", "publish", "--yes")["data"]["url"].endswith(path)
    assert "published" in CliRunner().invoke(cli, ["page", "list"]).output
    av("page", "withdraw")
    av("page", "withdraw", code=15)
    sql("DELETE FROM public_pages")
    assert "No public pages." in CliRunner().invoke(cli, ["page", "list"]).output


def test_public_pages_are_off_outside_a_live_cloud(monkeypatch):
    monkeypatch.delenv("AV_PUBLIC_PAGES", raising=False)
    assert public_pages.enabled() is False
    monkeypatch.setenv("AV_PUBLIC_PAGES", "1")
    monkeypatch.setattr(public_pages.edition, "is_cloud", lambda: True)
    assert public_pages.enabled() is True


def test_the_collaboration_operations_are_declared_by_their_areas():
    from python.av_areas.evaluation import area as evaluation
    from python.av_areas.governance import area as governance
    from python.av_areas.evaluation.service import company
    from python.av_areas.governance.service import collab as service

    assert {"governance.add_comment", "governance.publish_page"} <= {o.id for o in governance.AREA.operations}
    assert "evaluation.set_company_rules" in {o.id for o in evaluation.AREA.operations}
    assert callable(service.publish_page) and callable(company.set_rules)
    from av_cli import cmd_collab  # the 1.16 name of the four commands

    assert {cmd_collab.comment.name, cmd_collab.alerts.name, cmd_collab.page.name, cmd_collab.company.name} == {
        "comment", "alerts", "page", "company"}
