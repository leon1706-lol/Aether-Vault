"""Deleting projects and branches: hidden at once, restorable, and purged without taking shared history."""
# ruff: noqa: F811 -- pytest fixtures imported from other test modules
import json
from datetime import datetime, timedelta

import pytest
from click.testing import CliRunner

from test_accounts import api, bearer, inbox, sql  # noqa: F401
from test_server import _make_commit, client, db, server_module, tenancy_enforced  # noqa: F401
from test_trial_and_jobs import cloud, member, on_clock  # noqa: F401
from python.av_cli.main import cli  # noqa: E402
from python.av_server import trash  # noqa: E402

P = "proj-trash-1"


def push(db, seed, parent=None, project=P, branch=None):
    commit = _make_commit(seed, project_id=project, project_name="demo", parents=[parent] if parent else [])
    if parent:
        commit["parent_hash"] = parent
    assert db.post("/api/commits", json=commit).status_code == 201
    if branch:
        assert db.put(f"/api/refs/{project}/{branch}", json={"commit_hash": commit["hash"]}).status_code == 200
    return commit["hash"]


def commits(db, project=P):
    return {c["hash"] for c in db.get(f"/api/commits?project_id={project}").json()["commits"]}


def history(db):
    """main: one -> two; feature: one -> three -> four; returns the hashes."""
    one = push(db, "one", branch="main")
    two = push(db, "two", one, branch="main")
    three = push(db, "three", one)
    four = push(db, "four", three, branch="feature")
    return one, two, three, four


def test_a_deleted_branch_is_hidden_and_comes_back(db):
    one, two, three, four = history(db)
    assert db.delete(f"/api/projects/{P}/branches/main").status_code == 409
    assert db.delete(f"/api/projects/{P}/branches/nothing").status_code == 404
    item = db.delete(f"/api/projects/{P}/branches/feature").json()
    assert item["kind"] == "branch" and item["name"] == "feature"
    assert list(db.get(f"/api/refs?project_id={P}").json()) == [f"{P}/main"]
    assert db.get(f"/api/refs/{P}/feature").status_code == 404
    refused = db.put(f"/api/refs/{P}/feature", json={"commit_hash": two})
    assert refused.status_code == 403 and refused.json()["detail"]["error"] == "in_trash"
    assert [i["id"] for i in db.get("/api/trash").json()] == [item["id"]]
    assert db.post(f"/api/trash/{item['id']}/restore").status_code == 200
    assert db.get(f"/api/refs/{P}/feature").json()["commit_hash"] == four
    assert db.post(f"/api/trash/{item['id']}/restore").status_code == 404
    assert db.get("/api/trash").json() == []


def test_purging_a_branch_keeps_what_others_use(db):
    one, two, three, four = history(db)
    db.delete(f"/api/projects/{P}/branches/feature")
    assert db.post("/api/trash/empty").json() == {"purged": 1}
    assert commits(db) == {one, two}
    assert sql("SELECT purged_at FROM trash")[0][0] is not None
    assert db.get(f"/api/refs/{P}/main").json()["commit_hash"] == two


def test_a_deleted_project_refuses_pushes_until_restored_then_purges(db):
    one, *_ = history(db)
    other = push(db, "other", project="proj-keep", branch="main")
    item = db.delete(f"/api/projects/{P}").json()
    assert item["name"] == "demo"
    assert [p["project_id"] for p in db.get("/api/projects").json()["projects"]] == ["proj-keep"]
    assert commits(db) == set() and db.get(f"/api/refs/{P}/main").status_code == 404
    late = _make_commit("late", project_id=P, project_name="demo")
    refused = db.post("/api/commits", json=late)
    assert refused.status_code == 403 and refused.json()["detail"]["error"] == "in_trash"
    assert db.delete(f"/api/projects/{P}").status_code == 404
    assert db.delete("/api/projects/never").status_code == 404
    assert db.post(f"/api/trash/{item['id']}/restore").status_code == 200
    assert len(commits(db)) == 4 and db.get(f"/api/refs/{P}/main").status_code == 200

    branch = db.delete(f"/api/projects/{P}/branches/feature").json()
    again = db.delete(f"/api/projects/{P}").json()
    blocked = db.post(f"/api/trash/{branch['id']}/restore")
    assert blocked.status_code == 409 and blocked.json()["detail"]["error"] == "restore_the_project_first"
    assert again["id"] in [i["id"] for i in db.get("/api/trash").json()]
    db.post("/api/trash/empty")
    assert commits(db) == set() and commits(db, "proj-keep") == {other}
    assert sql(f"SELECT count(*) FROM refs WHERE name LIKE '{P}/%'")[0][0] == 0
    push(db, "fresh", branch="main")  # a purged project id is free again
    assert len(commits(db)) == 1


def test_a_frozen_project_cannot_be_deleted(db):
    history(db)
    assert db.post(f"/api/freeze/{P}", json={"frozen": True, "reason": "release"}).status_code == 200
    for path in (f"/api/projects/{P}", f"/api/projects/{P}/branches/feature"):
        answer = db.delete(path)
        assert answer.status_code == 409 and answer.json()["detail"]["error"] == "frozen"


def test_the_daily_job_purges_after_the_retention(db):
    history(db)
    db.delete(f"/api/projects/{P}/branches/feature")
    assert on_clock(db, trash.purge_due, days=29) == 0
    assert on_clock(db, trash.purge_due, days=31) == 1
    assert len(commits(db)) == 2


def test_an_enterprise_plan_keeps_the_trash_for_half_a_year(cloud):  # noqa: F811
    tokens = member(cloud, "boss@example.org")
    space = tokens["workspace"]
    sql("INSERT INTO licenses (id, tenant_id, license_id, firm, plan, users, key_text, starts_at, ends_at) VALUES "
        f"('l1', '{space}', 'x', 'f', 'enterprise', 10, 'manual', now() - interval '1 day', now() + interval '1 year')")
    commit = _make_commit("ent", project_id="p-ent", project_name="ent")
    assert cloud.post("/api/commits", json=commit, headers=bearer(tokens)).status_code == 201
    item = cloud.delete("/api/projects/p-ent", headers=bearer(tokens)).json()
    kept = datetime.fromisoformat(item["purge_at"]) - datetime.fromisoformat(item["deleted_at"])
    assert kept == timedelta(days=180)
    other = member(cloud, "other@example.org")
    assert cloud.get("/api/trash", headers=bearer(other)).json() == []
    assert cloud.post(f"/api/trash/{item['id']}/restore", headers=bearer(other)).status_code in (403, 404)
    assert cloud.delete("/api/projects/p-ent", headers=bearer(other)).status_code in (403, 404)


# --- the command line -----------------------------------------------------------------------------

@pytest.fixture
def repo(db, tmp_path, monkeypatch):
    """A local repository whose registry is the test server."""
    import requests

    def request(session, method, url, **kwargs):
        kwargs.pop("timeout", None)
        kwargs.pop("hooks", None)
        kwargs.pop("allow_redirects", None)
        return db.request(method, url.split("8000", 1)[-1], **kwargs)

    monkeypatch.setattr(requests.Session, "request", request)
    (tmp_path / ".av" / "refs" / "heads").mkdir(parents=True)
    (tmp_path / ".av" / "HEAD").write_text("ref: refs/heads/main", encoding="utf-8")
    (tmp_path / ".av" / "config").write_text(json.dumps(
        {"remote_url": "http://localhost:8000", "project_id": P, "project_name": "demo"}), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    return tmp_path


def av(*args, code=0):
    result = CliRunner().invoke(cli, ["--output", "json", *args])
    assert result.exit_code == code, (args, result.exit_code, result.output)
    return json.loads(result.output.strip().splitlines()[-1])


def test_delete_and_restore_from_the_command_line(db, repo):
    history(db)
    av("branch", "delete", "feature", code=15)
    av("branch", "remove", "feature", "--remote", code=15)
    deleted = av("branch", "delete", "feature", "--remote")["data"]
    assert deleted["deleted"] == "feature"
    assert av("trash", "list")["data"]["items"][0]["name"] == "feature"
    assert "feature" in CliRunner().invoke(cli, ["trash", "list"]).output
    av("trash", "restore", deleted["trash_id"])
    av("project", "delete", "demo", code=15)
    av("project", "delete", "nothing", "--yes", code=15)
    assert CliRunner().invoke(cli, ["project", "delete", "demo"], input="n\n").exit_code == 1
    shown = CliRunner().invoke(cli, ["project", "delete", "demo"], input="y\n")
    assert "av trash restore" in shown.output
    av("trash", "empty", code=15)
    assert CliRunner().invoke(cli, ["trash", "empty"], input="n\n").exit_code == 1
    assert av("trash", "empty", "--yes")["data"]["purged"] == 1
    assert "The trash is empty." in CliRunner().invoke(cli, ["trash", "list"]).output
    push(db, "a", project="p1", branch="main")
    push(db, "b", project="p2", branch="main")
    av("project", "delete", "demo", "--yes", code=15)  # two projects share the name
    assert "In the trash" in CliRunner().invoke(cli, ["project", "delete", "p1", "--yes"]).output
    history(db)
    assert "av trash restore" in CliRunner().invoke(cli, ["branch", "delete", "feature", "--remote"]).output
