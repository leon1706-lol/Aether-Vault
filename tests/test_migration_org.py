# ruff: noqa: F811 -- pytest fixtures imported from other test modules
"""Organisation migration: company rules, fair job order, dry run, suggested rights and the `av migrate org` commands."""
from __future__ import annotations

import json
from datetime import timedelta

import pytest
from click.testing import CliRunner

from test_accounts import sql  # noqa: F401
from test_migration_center import NOW, batch, clock, job, lease  # noqa: F401
from test_server import client, db  # noqa: F401
from test_trash import av, repo  # noqa: F401

from python.av_cli.main import cli
from python.av_integrations.rules import company as migration_policy

PLAN = {"bytes": 100, "verify": "full", "regions": {"source": "eu", "target": "eu"}, "conversions": ["lfs"],
        "data_classes": ["internal"], "retention_days": 5, "encrypted": True, "on_secret": "exclude"}
RULES = {"sources": ["git:*"], "targets": ["proj-*"], "regions": ["eu"], "max_bytes": 1000, "retention_days": 30,
         "verify": "full", "conversions": ["lfs"], "data_classes": ["internal"], "secrets": ["exclude"],
         "unencrypted_paths": False}


def set_rules(db, block):
    answer = db.put("/api/org-rules", json={"rules": {"migration": block}})
    assert answer.status_code == 200, answer.text


def test_rules_allow_a_plan_that_says_everything():
    assert migration_policy.refusals(RULES, "git:x", "proj-a", PLAN) == []
    assert migration_policy.refusals(None, "anything", "p", {}) == []


def test_rules_refuse_what_they_do_not_know():
    found = migration_policy.refusals(RULES, "svn:x", "other", {})
    assert len(found) == 10, found
    assert any("unknown" in reason for reason in found)


@pytest.mark.parametrize("change", [
    {"bytes": 2000}, {"bytes": True}, {"verify": "sample"}, {"regions": {"source": "us", "target": "eu"}},
    {"regions": {"source": "eu", "target": 3}}, {"conversions": ["pickle"]}, {"data_classes": ["secret"]},
    {"retention_days": 90}, {"encrypted": "yes"}, {"on_secret": "import"}])
def test_one_wrong_field_is_one_refusal(change):
    assert len(migration_policy.refusals(RULES, "git:x", "proj-a", {**PLAN, **change})) == 1


def test_the_connection_says_the_region():
    assert migration_policy.refusals({"regions": ["eu"]}, "s", "t", {"regions": {"source": "eu", "target": "eu"}},
                                     "us") == ["the source region us is not allowed"]


@pytest.mark.parametrize("block", [
    [], {"nope": 1}, {"sources": "git"}, {"sources": [""]}, {"max_bytes": 0}, {"max_bytes": True},
    {"require_approval": 1}, {"verify": "none"}, {"secrets": ["keep"]}])
def test_wrong_rules_are_rejected(db, block):
    assert db.put("/api/org-rules", json={"rules": {"migration": block}}).status_code == 422


def test_rules_hold_at_approval_and_again_when_a_worker_asks(db, clock):
    set_rules(db, {"max_bytes": 1000})
    big = job(db, batch(db), plan={"bytes": 5000}, approve=False)
    refused = db.post(f"/api/migration/jobs/{big['id']}/approve", json={"plan_hash": big["plan_hash"]})
    assert refused.status_code == 403 and "at most 1000" in refused.json()["detail"]["reason"]
    small = job(db, batch(db), plan={"bytes": 10})
    set_rules(db, {"max_bytes": 5})
    assert lease(db) == {"job": None}
    shown = db.get(f"/api/migration/jobs/{small['id']}").json()
    assert shown["state"] == "awaiting_approval" and shown["events"][-1]["kind"] == "job.refused"


def test_a_company_may_require_two_people(db, clock):
    set_rules(db, {"require_approval": True})
    mine = job(db, batch(db), approve=False)
    answer = db.post(f"/api/migration/jobs/{mine['id']}/approve", json={"plan_hash": mine["plan_hash"]})
    assert answer.status_code == 403 and "own job" in answer.text


def test_new_rules_can_be_tried_without_saving(db):
    body = {"rules": {"migration": {"max_bytes": 5}}, "plan": {"bytes": 10}}
    assert db.post("/api/org-rules/test", json=body).json()["refusals"]
    assert db.get("/api/org-rules").json() == {"rules": None}
    assert db.post("/api/org-rules/test", json={"rules": 3, "plan": {}}).status_code == 422
    assert db.post("/api/org-rules/test", json={"rules": {}, "plan": 3}).status_code == 422


def test_projects_take_turns_and_small_jobs_go_first(db, clock):
    where = batch(db, max_parallel=64)
    made = {}
    for name, project, size in (("big", "proj-a", 10 ** 12), ("a1", "proj-a", 10), ("a2", "proj-a", 20),
                                ("b1", "proj-b", 500)):
        made[job(db, where, target_project=project, plan={"bytes": size})["id"]] = name
    order = []
    for n in range(4):
        clock["now"] = NOW + timedelta(seconds=n + 1)
        found = lease(db, f"w{n}")["job"]
        order.append(made[found["id"]])
    assert order == ["a1", "b1", "a2", "big"]


def test_a_job_that_waited_an_hour_is_not_overtaken(db, clock):
    where = batch(db)
    old = job(db, where, plan={"bytes": 10 ** 12})
    clock["now"] = NOW + timedelta(hours=2)
    job(db, where, plan={"bytes": 1})
    assert lease(db)["job"]["id"] == old["id"]


def test_the_dry_run_lists_every_open_job(db, clock):
    where = batch(db)
    job(db, where, plan={"bytes": 10})
    job(db, where, plan={}, approve=False)
    set_rules(db, {"max_bytes": 5})
    found = db.get("/api/migration/dry-run").json()
    assert (found["bytes"], found["size_unknown"], found["refused"], len(found["jobs"])) == (10, 1, 2, 2)


def test_the_dry_run_shows_order_users_time_and_what_stays_behind(db, clock):
    where = batch(db)
    db.post("/api/migration/connections", json={"name": "hub", "kind": "git", "options": {"region": "eu"}})
    big = job(db, where, plan={"bytes": 900, "estimate": {"seconds": [3, 9]}, "on_secret": "exclude"})
    small = job(db, where, connection="hub", plan={
        "bytes": 1, "permissions": [{"user": "ann", "level": "admin"}, "junk", {"level": "read"}],
        "advice": {"needs": ["read access"], "not_taken": ["issues"]}, "estimate": "junk"})
    found = db.get("/api/migration/dry-run").json()
    first, second = found["jobs"]
    assert (first["id"], first["order"], second["id"]) == (small["id"], 1, big["id"])
    assert first["users"] == [{"user": "ann", "had": "admin"}] and first["region"] == "eu"
    assert first["stays_behind"] == ["issues"] and first["needs"] == ["read access"] and first["secrets"] == "asks"
    assert (second["seconds"], second["secrets"], second["users"]) == (9, "exclude", [])
    assert (found["seconds"], found["time_unknown"], found["users"]) == (9, 1, 1)


def test_a_batch_can_be_rescheduled(db, clock):
    where = batch(db)
    job(db, where)
    url = f"/api/migration/batches/{where}/schedule"
    assert db.post(url, json={"window_start": "01:00", "window_end": "02:00"}).status_code == 200
    assert lease(db) == {"job": None}
    assert db.post(url, json={"max_parallel": 3}).status_code == 200
    assert lease(db)["job"]
    assert db.post(url, json={"window_start": "01:00"}).status_code == 422
    assert db.post("/api/migration/batches/none/schedule", json={}).status_code == 404


def finished(db, report):
    found = job(db, batch(db))
    lease(db)
    done = db.post(f"/api/migration/jobs/{found['id']}/report",
                   json={"worker": "w1", "outcome": "finished", "report": report})
    assert done.status_code == 200, done.text
    return found["id"]


def test_old_rights_become_suggestions_that_never_grow(db, clock):
    for name in ("ada", "bo"):
        made = db.post("/api/users", json={"username": name})
        assert made.status_code in (200, 201), made.text
    listed = [{"user": "Ada", "level": "maintain"}, {"user": "Bo", "level": "weird"}, {"user": "Cy", "level": "admin"},
              {"user": "Di", "level": "none"}, {"level": "read"}, "junk"]
    job_id = finished(db, {"platform": "github", "permissions": listed})
    for foreign, name in (("Ada", "ada"), ("Bo", "bo"), ("Di", "ada")):
        assert db.post("/api/migration/identities", json={"source": "github", "foreign_user": foreign,
                                                          "username": name}).status_code == 201
    shown = db.get(f"/api/migration/jobs/{job_id}/permissions").json()
    assert shown["owner_known"] is False
    assert [(s["user"], s["role"], s["unclear"]) for s in shown["suggestions"]] == [
        ("Ada", "maintainer", False), ("Bo", "reader", True), ("Cy", "admin", False), ("Di", None, False)]
    url = f"/api/migration/jobs/{job_id}/permissions/apply"
    only = db.post(url, json={"only": "Ada"}).json()
    assert only["granted"] == [{"user": "Ada", "av_user": "ada", "role": "maintainer"}] and only["skipped"] == []
    rest = db.post(url, json={}).json()
    assert [g["user"] for g in rest["granted"]] == ["Bo"]
    assert {s["user"]: s["why"] for s in rest["skipped"]} == {"Cy": "no AV user is mapped", "Di": "no role"}
    assert sql("SELECT count(*) FROM role_bindings WHERE scope_id = 'proj-a'")[0][0] == 2


def test_from_the_command_line(db, repo, clock, tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_TOKEN", "t0k3n")
    monkeypatch.setenv("AV_SECRET_KEY", "k" * 32)
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"bytes": 10}), encoding="utf-8")
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"max_bytes": 5}), encoding="utf-8")
    (tmp_path / "bad.json").write_text("[1]", encoding="utf-8")

    av("connection", "add", "git1", "--kind", "git", "--secret-ref", "env:GIT_TOKEN")
    av("migrate", "org", "connection", "share", "git1")
    assert av("migrate", "org", "connection", "list")["data"]["connections"][0]["name"] == "git1"
    av("migrate", "org", "connection", "share", "missing", code=15)
    av("migrate", "org", "batch", "create", "x", "--window", "0100", code=15)
    where = av("migrate", "org", "batch", "create", "move", "--parallel", "3")["data"]["id"]
    av("migrate", "org", "schedule", where, "--window", "00:00-23:59", "--parallel", "2")
    assert av("migrate", "org", "batch", "list")["data"]["batches"]
    add = ("migrate", "org", "job", "add", "--batch", where, "--source", "git:x", "--target", "proj-a")
    av(*add, "--plan", str(tmp_path / "bad.json"), code=15)
    (tmp_path / "broken.json").write_text("{", encoding="utf-8")
    av(*add, "--plan", str(tmp_path / "broken.json"), code=15)
    one = av(*add, "--plan", str(plan), "--connection", "git1", "--repeat", "60")["data"]["id"]
    assert one in CliRunner().invoke(cli, ["migrate", "org", "job", "list", "--state", "awaiting_approval"]).output
    assert av("migrate", "org", "job", "list", "--batch", where)["data"]["jobs"]
    av("migrate", "org", "approve", one, code=15)
    assert CliRunner().invoke(cli, ["migrate", "org", "approve", one], input="n\n").exit_code == 1
    assert "approved" in CliRunner().invoke(cli, ["migrate", "org", "approve", one], input="y\n").output
    assert "job.approve" in CliRunner().invoke(cli, ["migrate", "org", "job", "show", one]).output
    av("migrate", "org", "assign", one, "ada")
    assert "no report yet" in CliRunner().invoke(cli, ["migrate", "org", "report", one]).output
    assert av("migrate", "org", "report", one)["data"]["report"] is None
    assert "1 jobs, 10 bytes known" in CliRunner().invoke(cli, ["migrate", "org", "dry-run"]).output
    av("migrate", "org", "cancel", one)
    two = av(*add)["data"]["id"]
    av("migrate", "org", "reject", two)
    av("migrate", "org", "retry", two, code=15)
    av("migrate", "org", "users", "map", "github", "Ada", "ada")
    assert "github:Ada -> ada" in CliRunner().invoke(cli, ["migrate", "org", "users", "list"]).output
    shown = CliRunner().invoke(cli, ["migrate", "org", "permissions", "show", two])
    assert "the source names none" in shown.output
    av("migrate", "org", "permissions", "apply", two, code=15)
    assert CliRunner().invoke(cli, ["migrate", "org", "permissions", "apply", two], input="n\n").exit_code == 1
    assert av("migrate", "org", "permissions", "apply", two, "--yes")["data"]["granted"] == []
    assert "Nothing to grant." in CliRunner().invoke(cli, ["migrate", "org", "permissions", "apply", two, "--yes",
                                                           "--only", "Ada"]).output
    av("migrate", "org", "connection", "remove", "git1")

    assert av("policy", "company", "test", str(rules), "--plan", str(plan))["data"]["refusals"]
    av("policy", "company", "test", str(tmp_path / "bad.json"), "--plan", str(plan), code=15)
    av("policy", "company", "test", str(tmp_path / "broken.json"), "--plan", str(plan), code=15)
    av("policy", "company", "set", "--migration", str(rules))
    assert av("policy", "company", "show")["data"]["rules"]["migration"] == {"max_bytes": 5}


def test_an_admin_is_offered_only_what_they_may_grant(db, clock):
    from types import SimpleNamespace

    from python.av_areas.integrations.server.routes import migration_admin
    from python.av_server.database import system_session_factory
    from python.av_server.models import DBMigrationJob

    job_id = finished(db, {"platform": "github", "permissions": [{"user": "Ada", "level": "admin"}]})

    async def suggest(scopes):
        async with system_session_factory() as session:
            session.info["bypass_rls"] = True
            found = await session.get(DBMigrationJob, job_id)
            request = SimpleNamespace(state=SimpleNamespace(scopes=scopes))
            return await migration_admin._suggestions(session, request, found)

    role = lambda scopes: db.portal.call(suggest, scopes)[0]["role"]  # noqa: E731
    assert role(["improver:write", "scorer", "user:write"]) == "trainer"
    assert role(["user:write"]) == "reader"
    assert role(["admin", "user:write"]) == "reader"


def test_certificates_from_the_command_line(db, repo, clock, tmp_path, monkeypatch):
    from test_migration_center import signed

    where = av("migrate", "org", "batch", "create", "move")["data"]["id"]
    one = av("migrate", "org", "job", "add", "--batch", where, "--source", "git:x", "--target", "proj-a")["data"]["id"]
    assert "No certificates" in CliRunner().invoke(cli, ["migrate", "org", "certificates"]).output
    av("migrate", "org", "approve", one, "--yes")
    lease(db)
    db.post(f"/api/migration/jobs/{one}/report",
            json={"worker": "w1", "outcome": "finished", "report": {"certificate": signed(tmp_path)}})
    row, = av("migrate", "org", "certificates")["data"]["certificates"]
    assert row["id"][:12] in CliRunner().invoke(cli, ["migrate", "org", "certificates"]).output
    target = tmp_path / "c.avcert.json"
    got = av("migrate", "org", "certificates", row["id"][:8], "-o", str(target))["data"]
    assert got["result"] == "complete" and json.loads(target.read_text(encoding="utf-8"))["certificate_version"] == 1
    assert "signed by" in CliRunner().invoke(cli, ["migrate", "org", "certificates", row["id"]]).output
    av("migrate", "org", "certificates", row["id"], "-o", str(target), code=15)


def test_whoever_rewrote_the_plan_may_not_approve_it_either(db, clock, monkeypatch):
    set_rules(db, {"require_approval": True})
    from python.av_areas.integrations.server.routes import migration as migration_routes

    monkeypatch.setattr(migration_routes, "_allowed", lambda request, scope="": ("00000000-0000-0000-0000-000000000001", request.headers["who"]))
    mine = job(db, batch(db, {"who": "ada"}), headers={"who": "ada"}, approve=False)
    changed = db.post(f"/api/migration/jobs/{mine['id']}/change", json={"plan": {"files": 4}}, headers={"who": "bo"}).json()
    answer = db.post(f"/api/migration/jobs/{mine['id']}/approve", json={"plan_hash": changed["plan_hash"]},
                     headers={"who": "bo"})
    assert answer.status_code == 403 and "own job" in answer.text
    assert db.post(f"/api/migration/jobs/{mine['id']}/approve", json={"plan_hash": changed["plan_hash"]},
                   headers={"who": "cy"}).status_code == 200


def test_the_summary_adds_up_jobs_and_finds_the_same_file_in_two(db, clock):
    where = batch(db)
    for number, extra in enumerate(({"digests": {"aa": 10, "bb": 5}, "counts": {"preserved": 2, "failed": 1}},
                                    {"digests": {"aa": 10}, "saved_bytes": 3, "bytes": "junk",
                                     "counts": {"referenced": 2, "unsupported": 1}})):
        job(db, where, source=str(number), target_project=f"p{number}", plan={"advice": {"not_taken": ["issues"]}})
        got = lease(db, f"w{number}")["job"]
        db.post(f"/api/migration/jobs/{got['id']}/report",
                json={"worker": f"w{number}", "outcome": "finished", "report": extra})
    job(db, batch(db), source="other", target_project="p9")
    found = db.get(f"/api/migration/summary?batch={where}").json()
    assert (found["jobs"], found["done"], found["items"], found["failed"], found["unsupported"]) == (2, 2, 6, 1, 1)
    assert (found["duplicate_files_across_jobs"], found["duplicate_bytes_across_jobs"]) == (1, 10)
    assert (found["estimated_savings_bytes"], found["bytes"], found["remaining_external"]) == (13, 0, 2)
    assert found["unsupported_metadata"] == ["issues"]
    assert db.get("/api/migration/summary").json()["jobs"] == 3
    assert "digests" not in db.get("/api/migration/jobs").json()[0]["report"]


def test_one_batch_is_shown_with_its_jobs(db, repo):
    where = batch(db, max_parallel=3)
    made = job(db, where)
    ran = CliRunner().invoke(cli, ["migrate", "org", "batch", "show", where])
    assert ran.exit_code == 0, ran.output
    assert "3 at once" in ran.output and made["id"] in ran.output
    assert CliRunner().invoke(cli, ["migrate", "org", "batch", "show", "none"]).exit_code == 15
    empty = CliRunner().invoke(cli, ["migrate", "org", "summary"])
    assert empty.exit_code == 0 and "Jobs: 1" in empty.output and "Not carried over" not in empty.output


def test_a_sensitive_project_needs_a_named_approver(db, clock):
    mine = job(db, batch(db), approve=False, target_project="secret-model")
    url = f"/api/migration/jobs/{mine['id']}/approve"
    set_rules(db, {"sensitive": ["secret-*"], "approvers": ["ann"]})
    answer = db.post(url, json={"plan_hash": mine["plan_hash"]})
    assert answer.status_code == 403 and "named approver" in answer.text
    who = db.get("/api/migration/jobs").json()[0]["requested_by"]
    set_rules(db, {"sensitive": ["secret-*"], "approvers": [who]})
    answer = db.post(url, json={"plan_hash": mine["plan_hash"]})
    assert answer.status_code == 403 and "own job" in answer.text, "sensitive means two people"


def test_whoever_approved_a_restricted_job_does_not_run_it(db, clock):
    job(db, batch(db))
    set_rules(db, {"require_approval": True})
    assert lease(db) == {"job": None}
    set_rules(db, {})
    assert lease(db)["job"]


def test_what_stays_behind_is_named_in_the_summary_and_the_dry_run(monkeypatch):
    from python.av_areas.integrations.command import migrate_org as cmd_migrate_org
    from python.av_core import outputmode

    monkeypatch.setattr(outputmode, "_OUTPUT_MODE", "text")  # an earlier test's `--output json` stays set
    row = {"order": 1, "id": "job-1", "target_project": "p", "bytes": None, "seconds": 3, "owner": "ann",
           "users": [], "region": None, "secrets": "asks", "stays_behind": ["issues"], "refusals": []}
    answers = {"dry-run": {"jobs": [row], "bytes": 0, "size_unknown": 1, "seconds": 3, "time_unknown": 0, "users": 0,
                           "refused": 0},
               "summary": {"jobs": 1, "states": {"queued": 1}, "bytes": 0, "commits": 0, "verified": 0, "transferred": 0,
                           "failed": 0, "unsupported": 0, "open": 0, "estimated_savings_bytes": 0,
                           "duplicate_files_across_jobs": 0, "remaining_external": 0,
                           "unsupported_metadata": ["wikis"]}}
    monkeypatch.setattr("av_areas.integrations.service.organisation._call",
                        lambda context, what, *args, **kwargs: answers[what])
    assert "Not carried over: wikis" in CliRunner().invoke(cmd_migrate_org.org, ["summary"]).output
    assert "stays behind: issues" in CliRunner().invoke(cmd_migrate_org.org, ["dry-run"]).output
