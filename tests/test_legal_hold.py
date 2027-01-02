# ruff: noqa: F811 -- pytest fixtures imported from other test modules
"""Legal hold: every path that deletes keeps a held project's data."""
from __future__ import annotations

import ast
from pathlib import Path

import pytest
from click.testing import CliRunner

from test_accounts import PASSWORD, api, bearer, inbox, owner, sql  # noqa: F401
from test_own_storage import bucket, connect, on_disk, upload  # noqa: F401
from test_trial_and_jobs import HASHES, cloud, member, on_clock  # noqa: F401
from test_server import client, db, tenancy_enforced  # noqa: F401
from test_trash import P, av, commits, history, push, repo  # noqa: F401

from python.av_cli.main import cli
from python.av_areas.accounts.server import trials
from python.av_areas.accounts.server import accounts
from python.av_server import callers, trash
from python.av_server.database import system_session_factory
from python.av_server.models import utcnow_naive

SERVER = Path(__file__).resolve().parents[1] / "python" / "av_server"


@pytest.fixture(autouse=True)
def one_person(monkeypatch):
    monkeypatch.delenv("AV_MIGRATION_FOUR_EYES", raising=False)


def hold(db, project=P, reason="case 7"):
    made = db.post(f"/api/holds/{project}", json={"reason": reason})
    assert made.status_code == 201, made.text
    return made.json()


def refused(answer) -> None:
    assert answer.status_code == 403, answer.text
    assert answer.json()["detail"] == {"error": "policy_denied", "reason": "legal hold"}


def test_a_hold_is_set_shown_and_released(db):
    history(db)
    assert db.post("/api/holds/unknown", json={"reason": "x"}).status_code == 404
    for body in ({}, {"reason": "  "}, {"reason": 3}, {"reason": "x" * 2001}, [1]):
        assert db.post(f"/api/holds/{P}", json=body).status_code == 422
    assert db.post(f"/api/holds/{P}", content=b"not json").status_code == 422
    assert db.post(f"/api/holds/{P}/release", json={"reason": "x"}).status_code == 404
    hold(db)
    assert db.post(f"/api/holds/{P}", json={"reason": "again"}).status_code == 409
    assert [h["project_id"] for h in db.get("/api/holds").json()] == [P]
    released = db.post(f"/api/holds/{P}/release", json={"reason": "closed"})
    assert released.json()["release_reason"] == "closed"
    assert db.get("/api/holds").json() == [] and len(db.get("/api/holds?released=true").json()) == 1
    shown = db.get(f"/api/holds/{P}").json()
    assert shown["held"] is False and shown["history"][0]["reason"] == "case 7"
    actions = [row[0] for row in sql("SELECT action FROM audit_log WHERE action LIKE 'hold.%' ORDER BY id")]
    assert actions == ["hold.set", "hold.released"]


def test_with_two_person_approval_somebody_else_releases(db, monkeypatch):
    history(db)
    hold(db)
    monkeypatch.setenv("AV_MIGRATION_FOUR_EYES", "1")
    answer = db.post(f"/api/holds/{P}/release", json={"reason": "done"})
    assert answer.status_code == 403 and "second person" in answer.json()["detail"]["reason"]
    sql("UPDATE legal_holds SET set_by = 'somebody else'")
    assert db.post(f"/api/holds/{P}/release", json={"reason": "done"}).status_code == 200


def test_a_held_project_and_its_branches_cannot_be_deleted(db):
    one, two, three, four = history(db)
    assert db.put(f"/api/refs/{P}/tags/v1", json={"commit_hash": one, "kind": "tag"}).status_code == 200
    hold(db)
    refused(db.delete(f"/api/projects/{P}"))
    refused(db.delete(f"/api/projects/{P}/branches/feature"))
    refused(db.delete(f"/api/refs/{P}/tags/v1"))
    refused(db.put(f"/api/refs/{P}/tags/v1", json={"commit_hash": two, "kind": "tag", "force": True}))
    assert db.put(f"/api/refs/{P}/main", json={"commit_hash": push(db, "five", two)}).status_code == 200
    assert len(commits(db)) == 5
    assert sql("SELECT count(*) FROM audit_log WHERE action = 'hold.refused'")[0][0] == 4


def test_what_is_already_in_the_trash_stays_there(db):
    history(db)
    other = push(db, "other", project="proj-keep", branch="main")
    db.delete(f"/api/projects/{P}/branches/feature")
    hold(db)
    refused(db.post("/api/trash/empty"))
    sql("UPDATE trash SET purge_at = now() - interval '1 day'")
    assert run_job(db, purge_due) == 0
    assert len(commits(db)) == 4 and other
    db.post(f"/api/holds/{P}/release", json={"reason": "closed"})
    assert run_job(db, purge_due) == 1
    assert len(commits(db)) == 2


def purge_due(session, now):
    return trash.purge_due(session, now)


def run_job(db, call):
    async def run():
        async with system_session_factory() as session:
            session.info["bypass_rls"] = True
            found = await call(session, utcnow_naive())
            await session.commit()
            return found

    return db.portal.call(run)


def test_retention_and_pruning_leave_held_records(db):
    history(db)
    push(db, "other", project="proj-keep", branch="main")
    hold(db)
    sql("UPDATE events SET ts = now() - interval '400 days'")
    sql("UPDATE audit_log SET ts = now() - interval '400 days'")
    held_events = sql(f"SELECT count(*) FROM events WHERE project_id = '{P}'")[0][0]
    assert held_events
    pruned = db.delete("/api/events?before_days=1").json()
    assert pruned["held_projects"] == 1 and pruned["deleted"] > 0
    assert sql(f"SELECT count(*) FROM events WHERE project_id = '{P}'")[0][0] == held_events
    before = sql("SELECT count(*) FROM audit_log")[0][0]
    refused(db.delete("/api/admin/audit?before_days=1"))
    assert db.delete("/api/admin/audit?before_days=1&dry_run=true").json()["would_delete"] == 0
    assert db.post("/api/admin/gc").status_code == 200
    assert sql("SELECT count(*) FROM audit_log")[0][0] >= before
    assert sql(f"SELECT count(*) FROM events WHERE project_id = '{P}'")[0][0] == held_events
    assert len(commits(db)) == 4


def test_from_the_command_line(db, repo):
    history(db)
    assert "No project is held." in CliRunner().invoke(cli, ["hold", "list"]).output
    assert "never held" in CliRunner().invoke(cli, ["hold", "show", "demo"]).output
    assert av("hold", "set", "demo", "--reason", "case 7")["data"]["project_id"] == P
    assert av("branch", "delete", "feature", "--remote", code=16)["error"]["code"] == "policy_denied"
    av("project", "delete", "demo", "--yes", code=16)
    assert "case 7" in CliRunner().invoke(cli, ["hold", "list"]).output
    assert av("hold", "show", P)["data"]["held"] is True
    assert av("hold", "release", "demo", "--reason", "closed")["data"]["released_by"]
    assert "released" in CliRunner().invoke(cli, ["hold", "list", "--released"]).output
    av("hold", "release", "demo", "--reason", "closed", code=15)


# Delete statements on data a hold protects. A function not named here must ask the hold itself.
PROTECTED = {"DBCommit", "DBRef", "DBTree", "DBObject", "DBRun", "DBRunCommit", "DBEvent", "DBAuditLog"}
SAFE_WITHOUT_ASKING = {
    "gc_run.run_gc": "removes only what no commit refers to; a held project keeps its commits",
    "gc_run.prune_audit": "its two callers pass the hold's conditions",
    "trash.purge": "called by empty_trash and purge_due, which ask first",
}


def test_every_delete_statement_asks_the_hold():
    unchecked, found = [], set()
    for path in sorted(SERVER.rglob("*.py")):
        if "migrations" in path.parts:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            body = ast.unparse(node)
            deletes = False
            for call in ast.walk(node):
                if not isinstance(call, ast.Call):
                    continue
                name = ast.unparse(call.func)
                if name in ("delete", "db.delete") or name.endswith("__table__.delete") or name == "shutil.rmtree":
                    target = ast.unparse(call)
                    deletes = deletes or name == "shutil.rmtree" or any(
                        model in target for model in PROTECTED) or target == "db.delete(ref)"
            if deletes:
                key = f"{path.stem}.{node.name}"
                found.add(key)
                if key not in SAFE_WITHOUT_ASKING and "holds." not in body:
                    unchecked.append(key)
    assert unchecked == []
    assert set(SAFE_WITHOUT_ASKING) <= found, "a listed function no longer deletes"


def test_a_held_cloud_workspace_keeps_its_data(cloud):
    tokens = member(cloud, "one@example.org")
    cloud.post("/api/account/trial", json=HASHES, headers=bearer(tokens))
    tenant = tokens["workspace"]
    sql("INSERT INTO legal_holds (tenant_id, project_id, reason, set_by, created_at) "
        f"VALUES ('{tenant}', 'p', 'case', 'x', now())")

    def expire(session, now):
        return trials.expire_cloud_data(session, None, now)

    def wipe(session, now):
        return trials.delete_workspace_data(session, tenant, None)

    assert on_clock(cloud, expire, 500) == []
    assert on_clock(cloud, wipe) is None
    assert not sql(f"SELECT settings -> 'purge' FROM tenants WHERE id = '{tenant}'")[0][0]
    sql("UPDATE legal_holds SET released_at = now()")
    assert on_clock(cloud, expire, 500) == [] and on_clock(cloud, expire, 502) == [tenant]


def test_an_account_of_a_held_workspace_is_switched_off_not_deleted(api):
    boss = owner(api)
    code = api.post("/api/account/invites", json={}, headers=bearer(boss)).json()["code"]
    api.post("/api/account/signup", json={"username": "ann", "password": PASSWORD, "code": code})
    api.fresh()
    ann = api.post("/api/account/login", json={"login": "ann", "password": PASSWORD}).json()
    assert api.post("/api/account/delete", json={"password": PASSWORD}, headers=bearer(ann)).status_code == 200
    sql("INSERT INTO legal_holds (tenant_id, project_id, reason, set_by, created_at) "
        f"VALUES ('{ann['workspace']}', 'p', 'case', 'x', now())")

    def purge(session, now):
        return accounts.purge_due_accounts(session, now)

    assert on_clock(api, purge, 20) == 0
    assert sql("SELECT suspended_at IS NOT NULL FROM accounts WHERE username = 'ann'")[0][0]
    assert on_clock(api, purge, 21) == 0
    sql("UPDATE legal_holds SET released_at = now()")
    assert on_clock(api, purge, 22) == 1
    assert sql("SELECT count(*) FROM accounts WHERE username = 'ann'")[0][0] == 0


def test_moving_a_held_workspaces_files_keeps_the_old_copies(db, bucket):
    history(db)
    sha256 = upload(db, b"kept in both places" * 100)
    connect(db)
    hold(db)
    assert db.post("/api/storage/migrate", json={}).json()["moved"] == 1
    assert on_disk(sha256) and any(sha256 in key for key in bucket.files)


def test_retention_without_a_hold_prunes_and_a_scope_is_needed(db, monkeypatch):
    history(db)
    sql("UPDATE events SET ts = now() - interval '400 days'")
    assert db.post("/api/admin/gc").status_code == 200
    assert sql("SELECT count(*) FROM events WHERE kind = 'ref'")[0][0] == 0
    monkeypatch.setattr(callers.authz, "has_scope", lambda *_: False)
    answer = db.post(f"/api/holds/{P}", json={"reason": "x"})
    assert answer.status_code == 403 and "hold:manage" in answer.text
