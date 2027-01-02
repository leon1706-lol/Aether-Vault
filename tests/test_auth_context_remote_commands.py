"""`av auth` doctor/rotate/add-user/remove-user, `av context` search/show/validate/diff and `av remote` JSON output."""
import json

import pytest
from click.testing import CliRunner

from python.av_engine import client as client_mod
from python.av_cli import docker_runtime, main as main_mod
from python.av_cli.main import cli


def av(*args):
    return CliRunner().invoke(cli, list(args))


def data(result):
    assert result.exit_code == 0, result.output
    return json.loads(result.output)["data"]


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    monkeypatch.setattr(client_mod.VaultClient, "server_available", lambda self: False)
    assert av("init", "--mode", "local", "--yes", "--no-repl").exit_code == 0
    (tmp_path / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
    monkeypatch.setattr(main_mod, "_find_source_root", lambda: tmp_path)
    monkeypatch.setattr(docker_runtime, "check_docker_running", lambda: docker_runtime.DockerCheckResult.RUNNING)
    monkeypatch.setattr(docker_runtime, "restart_service", lambda *a, **k: True)
    return tmp_path


def stored_users(repo):
    raw = docker_runtime.read_env_token(repo / "docker-compose.yml", key="AV_AUTH_USERS")
    return json.loads(raw) if raw else {}


def test_auth_user_lifecycle(repo):
    assert "No per-user tokens" in av("auth", "list-users").output
    added = data(av("--output", "json", "auth", "add-user", "dee", "tok-dee-1234", "--expires-in-days", "5", "--scope", "review", "--scope", "eval:write"))
    assert added["added"] and added["scopes"] == ["eval:write", "review"] and added["expires_at"]
    text = av("auth", "add-user", "eve", "tok-eve-5678", "--expires-in-days", "2", "--scope", "review").output
    assert "Expires:" in text and "Scopes: review" in text
    assert data(av("--output", "json", "auth", "add-user", "dee"))["reason"] == "already_exists"
    assert "already exists" in av("auth", "add-user", "dee").output
    listed = av("auth", "list-users").output
    assert "dee: " in listed and "(expires " in listed and "[scopes: eval:write, review]" in listed
    rows = data(av("--output", "json", "auth", "list-users"))["users"]
    assert [r["name"] for r in rows] == ["dee", "eve"] and rows[0]["masked_token"].endswith("1234")
    rotated = data(av("--output", "json", "auth", "rotate", "--user", "dee"))
    assert rotated["user"] == "dee" and stored_users(repo)["dee"]["expires_at"] == added["expires_at"]
    assert stored_users(repo)["dee"]["token"] == rotated["token"]
    assert "Rotated dee's token" in av("auth", "rotate", "--user", "dee").output
    assert "No such user 'zed'" in av("auth", "rotate", "--user", "zed").output
    assert av("--output", "json", "auth", "rotate", "--user", "zed").exit_code == 15
    assert data(av("--output", "json", "auth", "remove-user", "dee"))["removed"] is True
    assert data(av("--output", "json", "auth", "remove-user", "dee"))["reason"] == "not_found"
    assert "No such user" in av("auth", "remove-user", "dee").output
    assert "revoked" in av("auth", "remove-user", "eve").output
    assert stored_users(repo) == {}


def test_auth_rotate_owner_and_bad_user_map(repo):
    owner = data(av("--output", "json", "auth", "rotate"))
    assert owner["user"] is None and len(owner["token"]) > 20
    assert "Rotated the token" in av("auth", "rotate").output
    docker_runtime.write_env_token(repo / "docker-compose.yml", "not json", key="AV_AUTH_USERS")
    assert av("auth", "list-users").exit_code != 0
    docker_runtime.write_env_token(repo / "docker-compose.yml", "[1]", key="AV_AUTH_USERS")
    assert "must be a JSON object" in av("auth", "list-users").output


def test_auth_doctor_reports_each_check(repo, monkeypatch):
    anonymous = data(av("--output", "json", "auth", "doctor"))
    names = {c["name"]: c["ok"] for c in anonymous["checks"]}
    assert names["token_configured"] is False and names["server_reachable"] is False and anonymous["healthy"] is False
    av("auth", "set-token", "tok-doctor-9999")
    unreachable = data(av("--output", "json", "auth", "doctor"))
    assert any(c["name"] == "token_authenticates" and not c["ok"] and "unreachable" in c["detail"] for c in unreachable["checks"])
    text = av("auth", "doctor").output
    assert "[FAIL]" in text and "fix:" in text and "Problems found" in text
    monkeypatch.setattr(client_mod.VaultClient, "server_available", lambda self: True)
    monkeypatch.setattr(client_mod.VaultClient, "fetch_all_refs", lambda self: {})
    docker_runtime.write_env_token(repo / "docker-compose.yml", json.dumps({"a": "b"}), key="AV_AUTH_USERS")
    ok = av("auth", "doctor")
    assert ok.exit_code == 0 and "Healthy." in ok.output and "valid JSON" in ok.output

    def reject(self):
        raise client_mod.AuthenticationError("no")

    monkeypatch.setattr(client_mod.VaultClient, "fetch_all_refs", reject)
    docker_runtime.write_env_token(repo / "docker-compose.yml", "{broken", key="AV_AUTH_USERS")
    bad = data(av("--output", "json", "auth", "doctor"))
    states = {c["name"]: c["ok"] for c in bad["checks"]}
    assert states["token_authenticates"] is False and states["auth_users_parses"] is False


def test_context_notes_search_and_show(repo):
    assert "No notes yet" in av("context", "show").output
    assert "No notes match" in av("context", "search", "x").output
    av("context", "note", "LR 3e-4 diverged", "--agent", "bot")
    av("context", "note", "Batch 64 is fine")
    shown = av("context", "show").output
    assert "bot: LR 3e-4 diverged" in shown and "anonymous: Batch 64 is fine" in shown
    assert data(av("--output", "json", "context", "search", "lr"))["count"] == 1
    assert data(av("--output", "json", "context", "search", "lr", "--case-sensitive"))["count"] == 0
    assert "bot: LR" in av("context", "search", "diverged").output
    assert data(av("--output", "json", "context", "search", "batch", "--since", "2999-01-01"))["count"] == 0
    assert data(av("--output", "json", "context", "search", "batch", "--run", "nope"))["count"] == 0
    assert len(data(av("--output", "json", "context", "show"))["notes"]) == 2


def test_context_validate_and_diff(repo):
    assert av("context", "validate").exit_code == 15
    assert av("context", "diff", "--against", "missing.avh").exit_code == 15
    (repo / "a.txt").write_text("1")
    av("add", "a.txt")
    av("commit", "-m", "first", "--no-upload", "--metric", "loss=1")
    assert av("handoff").exit_code == 0
    valid = av("context", "validate")
    assert valid.exit_code == 0 and "v2 structural contract" in valid.output
    assert data(av("--output", "json", "context", "validate"))["valid"] is True
    baseline = repo / "baseline.avh"
    baseline.write_text((repo / "handoff.avh").read_text(encoding="utf-8"), encoding="utf-8")
    av("context", "note", "new insight")
    (repo / "b.txt").write_text("2")
    av("add", "b.txt")
    av("commit", "-m", "second", "--no-upload", "--metric", "loss=0.5")
    text = av("context", "diff", "--against", str(baseline)).output
    assert "+ note: new insight" in text and "~ metric loss: 1" in text
    as_json = data(av("--output", "json", "context", "diff", "--against", str(baseline)))
    assert as_json["notes_added"] == ["new insight"] and as_json["metrics_changed"]["loss"]["to"] == 0.5
    snaps = repo / "Aether-Handoff" / "snapshots"
    snaps.mkdir(parents=True, exist_ok=True)
    (snaps / "one.avh").write_text(baseline.read_text(encoding="utf-8"), encoding="utf-8")
    assert data(av("--output", "json", "context", "diff"))["against"] == "(latest snapshot)"
    (snaps / "two.avh").write_text("{broken", encoding="utf-8")
    assert data(av("--output", "json", "context", "diff"))["notes_added"] == ["new insight"]
    (repo / "handoff.avh").write_text(json.dumps({"avh_version": 1, "bogus": True}), encoding="utf-8")
    broken = av("context", "validate")
    assert broken.exit_code == 1 and "problem:" in broken.output


def test_remote_json_surfaces(repo, monkeypatch):
    assert data(av("--output", "json", "remote", "add", "backup", "http://b:8000"))["added"] == "backup"
    names = [r["name"] for r in data(av("--output", "json", "remote", "list"))["remotes"]]
    assert names == ["origin", "backup"] and "backup\thttp://b:8000" in av("remote").output
    assert data(av("--output", "json", "remote", "set-url", "backup", "http://c:8000"))["url"] == "http://c:8000"
    assert "now points at http://c:8000" in av("remote", "set-url", "backup", "http://c:8000").output
    shown = data(av("--output", "json", "remote", "show", "backup"))
    assert shown["reachable"] is False and shown["pending_push"] == 0 and shown["default"] is False
    text = av("remote", "show", "backup").output
    assert "* remote backup" in text and "reachable: no" in text
    assert av("remote", "show", "ghost").exit_code == 15
    assert data(av("--output", "json", "remote", "rename", "backup", "mirror"))["to"] == "mirror"
    assert data(av("--output", "json", "remote", "remove", "mirror"))["removed"] == "mirror"
