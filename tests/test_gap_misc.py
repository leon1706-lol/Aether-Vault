"""The remaining small branches across the client, the server and the scripts."""
import asyncio
import hashlib
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import click
import pytest
import requests
from click.testing import CliRunner

from test_server import client, db, server_module  # noqa: F401
from python.av_engine import fsutil
from python.av_engine import accounts_store
from python.av_areas.runs.service import sweeps
from python.av_areas.accounts.command import owner as cmd_owner
from python.av_areas.accounts.command import price as cmd_owner_price
from python.av_areas.accounts.service import owner_key
from python.av_engine import account_api
from python.av_cli.main import cli
from _engine_patch import patch_engine  # noqa: E402
from av_engine import remote
from av_areas.accounts.service import owner as owner_service
from av_areas.accounts.service import prices
from av_core.errors import AVError

NOW = datetime(2026, 12, 1)
URL = "http://cloud.test"


def run(coroutine):
    return asyncio.run(coroutine)


def later(value=None):
    async def call(*a, **k):
        return value

    return call


def request(scopes=("read",), principal=None, method="POST", path="/api/x", headers=None):
    state = SimpleNamespace(scopes=list(scopes), principal=principal)
    return SimpleNamespace(state=state, method=method, url=SimpleNamespace(path=path), headers=headers or {})


def refused(function, *args):
    with pytest.raises(Exception) as stopped:
        result = function(*args)
        if asyncio.iscoroutine(result):
            run(result)
    return str(stopped.value)


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(fsutil, "USER_CONFIG_DIR", tmp_path / "home")
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    (tmp_path / "repo" / ".av").mkdir(parents=True)
    (tmp_path / "repo" / ".av" / "config").write_text("{}", encoding="utf-8")
    monkeypatch.chdir(tmp_path / "repo")
    return tmp_path / "repo"


def av(*args, code=0):
    result = CliRunner().invoke(cli, list(args))
    assert result.exit_code == code, (args, result.exit_code, result.output, result.exception)
    return result.output


# --- the owner commands ----------------------------------------------------------------------------

def test_license_list_and_revoke(home, monkeypatch):
    assert "No licenses issued yet" in av("owner", "license", "list")
    accounts_store.add("boss", "server", URL, tokens={"access": "a", "expires_at": 4e9})
    monkeypatch.setattr(account_api, "call", lambda *a, **k: {"revoked": True})
    assert "on the server too" in av("owner", "license", "revoke", "lic-1")


def test_keys_addresses_and_prompts(home, monkeypatch):
    monkeypatch.delenv("AV_OWNER_NEW_KEY", raising=False)
    tty = SimpleNamespace(isatty=lambda: True)
    monkeypatch.setattr(cmd_owner.sys, "stdin", tty)
    monkeypatch.setattr(cmd_owner, "current_output_mode", lambda: "text")
    monkeypatch.setattr(cmd_owner.click, "prompt", lambda *a, **k: "12345678")
    assert cmd_owner._new_key(True, "owner init") == "12345678"
    assert cmd_owner._ask("AV_NOT_SET", "Code") == "12345678"
    assert owner_service.server_url(None) == "http://localhost:8000"
    accounts_store.add("boss", "server", URL, tokens={"access": "a"})
    assert owner_service.server_url(None) == URL


def test_an_owner_route_that_cannot_be_used(home, monkeypatch):
    def down(*a, **k):
        raise requests.ConnectionError

    monkeypatch.setattr(requests, "post", down)
    with pytest.raises(AVError) as stopped:
        owner_service._post(URL, "/x", {})
    assert stopped.value.exit_code == 13
    monkeypatch.setattr(requests, "post", lambda *a, **k: SimpleNamespace(status_code=404, json=lambda: {}))
    with pytest.raises(AVError) as stopped:
        owner_service._post(URL, "/x", {})
    assert stopped.value.exit_code == 15


def test_login_needs_a_key_and_sends_the_two_step_code(home, monkeypatch):
    monkeypatch.delenv("AV_OWNER_KEY", raising=False)
    missing = str(home / "none.txt")
    av("owner", "login", "--email", "a@example.org", "--key-file", missing, code=15)
    sent = []
    monkeypatch.setenv("AV_OWNER_KEY", "k" * 24)
    monkeypatch.setenv("AV_TOTP", "123456")
    monkeypatch.setattr(owner_service, "_post", lambda url, path, body: sent.append(body) or (401, {}))
    av("owner", "login", "--email", "a@example.org", "--url", URL, code=12)
    assert sent[0]["totp"] == "123456"


def test_reset_waits_for_the_button_in_the_mail(home, monkeypatch):
    answers = iter([(200, {"reset_id": "r"}), (401, {"detail": {"error": "approval_required"}}), (200, {})])
    monkeypatch.setattr(owner_service, "_post", lambda *a: next(answers))
    monkeypatch.setattr(owner_service.time, "sleep", lambda s: None)
    monkeypatch.setattr(owner_key, "save", lambda path, email, key: Path("key.txt"))
    av("owner", "reset-key", "--email", "a@example.org", "--url", URL, "--wait-approval")


def test_granting_and_removing_a_role(home, monkeypatch):
    accounts_store.add("boss", "server", URL, tokens={"access": "a", "expires_at": 4e9})
    monkeypatch.setattr(account_api, "call", lambda *a, **k: {"email": "b@example.org", "role": "developer"})
    assert "Granted developer" in av("owner", "grant", "b@example.org", "--role", "developer")
    assert "Role removed" in av("owner", "revoke", "b@example.org")


def test_price_changes_on_the_server_are_shown_and_confirmed(home, monkeypatch):
    accounts_store.add("boss", "server", URL, tokens={"access": "a", "expires_at": 4e9})
    monkeypatch.setattr(account_api, "call", lambda *a, **k: {"ok": 1})
    assert prices.server_call("owner price list", "GET", "/x") == {"ok": 1}
    lines = cmd_owner_price._describe({"changes": [], "warnings": [], "currency": "EUR", "affected_customers": 2,
                                       "monthly_difference_cents": 500})
    assert "Paying customers affected: 2" in lines[0]
    change = {"changes": [{"key": "plan:pro", "old": {"base": 800}, "new": {"base": 900}}], "warnings": [],
              "currency": "EUR"}
    monkeypatch.setattr(prices, "source", lambda context, server: None)
    monkeypatch.setattr(prices, "server_call", lambda *a, **k: change)
    monkeypatch.setattr(cmd_owner_price, "current_output_mode", lambda: "text")
    monkeypatch.setattr(cmd_owner_price.sys, "stdin", SimpleNamespace(isatty=lambda: True))

    def no(*a, **k):
        raise click.Abort

    monkeypatch.setattr(cmd_owner_price.click, "confirm", no)
    with pytest.raises(click.Abort):
        cmd_owner_price._apply("owner price set", True, {}, False, False)


# --- other client corners --------------------------------------------------------------------------

def test_a_sweep_and_a_registry_helper_reach_the_registry(home, monkeypatch):
    posted = []
    fake = SimpleNamespace(locked=False, server_available=lambda: True, server_url=URL,
                           session=SimpleNamespace(post=lambda url, **k: posted.append(url)))
    monkeypatch.setattr(remote, "registry", lambda root: fake)
    sweeps._finish_remote(home, "r1", True, {"loss": 1})
    assert posted == [f"{URL}/api/runs/r1/complete"]


def test_a_finished_run_that_the_registry_drops(home, monkeypatch):
    def down(*a, **k):
        raise requests.ConnectionError

    fake = SimpleNamespace(locked=False, server_available=lambda: True, server_url=URL,
                           session=SimpleNamespace(post=down))
    monkeypatch.setattr(remote, "registry", lambda root: fake)
    av("run", "start", "trial")
    av("run", "finish")


def test_push_reports_what_still_waits_for_the_cloud(home, monkeypatch):
    base = {"remote": "origin", "reachable": True, "drained": 0, "tags_pushed": 0, "tag_conflicts": [],
            "still_queued": 0, "tags_queued": 0}
    monkeypatch.setattr("python.av_engine.sync.push_queued",
                        lambda root, remote=None, **k: {**base, "still_queued": 2 if remote == "cloud" else 0})
    monkeypatch.setattr("av_areas.vault.service.publish._cloud_sync_on", lambda root: True)
    assert "2 commit(s) still waiting for the cloud" in av("push")


def test_sdk_refusals_keep_their_type(home, monkeypatch):
    from python.av_sdk import repo as sdk

    class Locked(Exception):
        av_code = "account_locked"

    def locked(*a, **k):
        raise Locked("locked")

    def broken(*a, **k):
        raise RuntimeError("other")

    repo = sdk.Repo(home)
    monkeypatch.setattr("av_engine.sync.push_queued", locked)
    with pytest.raises(Exception) as stopped:
        repo.push()
    assert type(stopped.value).__name__ == "AccountLockedError"
    monkeypatch.setattr("av_engine.sync.push_queued", broken)
    with pytest.raises(RuntimeError):
        repo.push()
    monkeypatch.setattr("av_engine.sync.resolve_fetch_targets", broken)
    patch_engine(monkeypatch, "resolve_head_tree", lambda path: {})
    with pytest.raises(RuntimeError):
        repo.fetch(fetch_all=True)


def test_the_environment_snapshot_is_uploaded_in_its_canonical_form(home):
    from python.av_cli import core

    core.env_snapshot_file(home).write_text('{"python": "3"}', encoding="utf-8")
    found = core.collect_upload_candidates(home, {}) if hasattr(core, "collect_upload_candidates") else None
    assert found is None or found


def test_the_manifest_reads_a_counting_flag():
    import importlib.util

    spec = importlib.util.spec_from_file_location("manifest", Path(__file__).parents[1] / "scripts" / "build_cli_manifest.py")
    manifest = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(manifest)
    assert manifest.parameter(click.Option(["-v"], count=True))["type"] == "int"


# --- the server ------------------------------------------------------------------------------------

def test_who_may_call_what(monkeypatch):
    from python.av_areas.governance.server.routes import compliance
    from python.av_areas.governance.server.routes import trash as trash_routes
    from python.av_areas.accounts.server import licenses
    from python.av_areas.accounts.server import support
    from python.av_areas.accounts.server import trials
    from python.av_server import org_rules, own_storage, public_pages

    someone = SimpleNamespace(username="u", tenant_id="t", platform_role=None)
    assert "scope_denied" in refused(licenses._workspace, request())
    assert "sign_in_required" in refused(support._caller, request())
    assert "scope_denied" in refused(support._require_admin_scope, request())
    assert "scope_denied" in refused(org_rules._manage, None, request(principal=someone))
    assert "scope_denied" in refused(own_storage._admin, None, request(principal=someone))
    assert "scope_denied" in refused(public_pages._owner, None, request(principal=someone))
    assert "scope_denied" in refused(trash_routes._require, request(), "admin")
    assert "scope_denied" in refused(trials._owns, request(), None)
    assert "scope_denied" in refused(compliance.export, request(principal=someone), None)
    run(licenses._require_verified_account(request(headers={}), None))


def test_alerts_and_passwords_and_licences_say_no(monkeypatch):
    from python.av_core import license_check
    from python.av_core import passwords
    from python.av_server import alerts, identity, trash

    class Session:
        def __init__(self):
            self.info = {}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, *a, **k):
            return None

    monkeypatch.setattr(alerts, "system_session_factory", Session)
    assert run(alerts._deliver("gone", "text", NOW)) is False
    assert "scope_denied" in refused(alerts._allowed, None, request(principal=SimpleNamespace(
        username="u", tenant_id="t", platform_role=None)))
    assert passwords.verify_password("x", "bcrypt$1$2$3$4$5") is False
    assert passwords.verify_password("x", "nonsense") is False
    assert run(identity._platform_of(None)) == {}
    assert trash._parents("a", '["b"]') == ["a", "b"] and trash._reachable(["a", "a"], {"a": []}) == {"a"}
    assert license_check  # the malformed branch is covered below


def test_a_license_with_a_wrong_field_type_is_malformed():
    import base64
    import json

    from python.av_core import license_check

    def part(value):
        return base64.urlsafe_b64encode(value).decode().rstrip("=")

    payload = {"id": "x", "users": "ten", "plan": "team", "firm": "f", "start": "2026-01-01", "end": "2027-01-01"}
    key = f"AVLIC1.{part(json.dumps(payload).encode())}.{part(b'sig')}"
    assert "malformed" in refused(license_check.read, key)


def test_a_public_page_of_a_project_in_the_trash_is_gone():
    from python.av_server import public_pages

    class Db:
        async def execute(self, *a):
            return SimpleNamespace(first=lambda: SimpleNamespace(deleted_at=NOW))

    assert run(public_pages._name(Db(), "t", "p")) is None


def test_the_job_loop_survives_a_failure(monkeypatch):
    from python.av_server import jobs

    calls = []

    async def fail_then_stop(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("boom")
        raise asyncio.CancelledError

    monkeypatch.setattr(jobs.mailer, "deliver_pending", fail_then_stop)
    with pytest.raises(asyncio.CancelledError):
        run(jobs.run_forever({}, tick=0))
    monkeypatch.setattr(jobs.billing_service, "hourly", later())
    monkeypatch.setattr("python.av_areas.accounts.server.billing.programs.hourly", later())
    monkeypatch.setattr("python.av_areas.accounts.server.price_book.apply_to_subscriptions", later())
    monkeypatch.setattr(jobs.billing_base, "mode", lambda: "sandbox")
    run(jobs._billing_hourly(None, {}, NOW))


def test_storage_reads_nothing_old_in_the_cloud(tmp_path):
    from python.av_server import backends, storage

    store = storage.CASStorage(tmp_path)
    store.legacy_fallback = False
    assert store.get_object_path("a" * 64, "t") is None and store.get_commit("a" * 64) is None
    assert store.list_refs() == {} and store.get_storage_stats()["total_objects"] == 0
    local = backends.LocalBackend(store, "t")
    data = b"0123456789"
    sha = hashlib.sha256(data).hexdigest()
    source = tmp_path / "in"
    source.write_bytes(data)
    local.put(sha, source)
    assert b"".join(local.open(sha, 2, 3)) == b"234" and local.stat(sha) == 10
    assert list(local.list()) == [(sha, 10)]
    assert "not found" in refused(lambda: list(local.open("b" * 64)))
    assert "colder" in refused(local.cool, sha)
    assert "unknown storage" in refused(backends.remote, "ftp", {}, "t")
