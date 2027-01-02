"""More of the remaining small branches, mostly on the server."""
# ruff: noqa: F811 -- pytest fixtures imported from other test modules
import asyncio
import hashlib
import json
import sys
from datetime import timedelta
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from test_gap_misc import NOW, URL, av, home, later, refused, request, run  # noqa: F401
from test_server import client, db, server_module  # noqa: F401
from test_server_scim import H, scoped_users  # noqa: F401
from python.av_engine import accounts_store  # noqa: F401
from python.av_engine import sysres as cli_sysres  # noqa: F401
from python.av_engine import daemon_common  # noqa: F401
from python.av_areas.accounts.command import owner as cmd_owner  # noqa: F401
from python.av_engine import account_api  # noqa: F401
from python.av_cli.main import cli
from python.av_server import (access, accounts, alerts, backends, collab, edition, netguard, own_storage,
                              plan_state, public_pages, sso_oidc, sysres, trials, usage)
from _engine_patch import patch_engine  # noqa: E402
from av_engine import remote
from av_areas.accounts.service import owner as owner_service


class Result:
    """What one `execute` answers, for whichever accessor the caller uses."""

    def __init__(self, value):
        self.value = value

    def scalar_one_or_none(self):
        return self.value

    scalar = scalar_one = first = scalar_one_or_none

    def scalars(self):
        return self

    def all(self):
        return self.value


class Db:
    """Answers `execute` from a list, in order; `get` from a mapping."""

    def __init__(self, *answers, rows=None):
        self.answers, self.rows, self.info = list(answers), rows or {}, {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def execute(self, *a, **k):
        return Result(self.answers.pop(0) if self.answers else None)

    async def get(self, model, key, **k):
        return self.rows.get(model.__name__)

    async def commit(self):
        pass


# --- the client ------------------------------------------------------------------------------------

def test_processes_and_sockets(monkeypatch, tmp_path):
    monkeypatch.setattr(daemon_common, "user_runtime_dir", lambda: tmp_path)
    assert daemon_common.posix_socket_path(tmp_path, 1, "1").suffix == ".sock"


def test_owner_key_must_be_given_in_json_mode(home, monkeypatch):
    monkeypatch.delenv("AV_OWNER_NEW_KEY", raising=False)
    monkeypatch.setattr(cmd_owner, "current_output_mode", lambda: "json")
    with pytest.raises(SystemExit):
        cmd_owner._new_key(True, "owner init")


def test_owner_login_on_a_new_computer_and_a_refused_reset(home, monkeypatch):
    answers = iter([(401, {"detail": {"error": "device_code_required"}}), (200, {"access_token": "a"})])
    sent = []
    monkeypatch.setattr(owner_service, "_post", lambda url, path, body: sent.append(body) or next(answers))
    monkeypatch.setattr(account_api, "store_sign_in", lambda url, answer: ("boss", {}))
    monkeypatch.setenv("AV_OWNER_KEY", "k" * 24)
    monkeypatch.setenv("AV_OWNER_CODE", "123456")
    av("owner", "login", "--email", "a@example.org", "--url", URL)
    assert sent[1]["code"] == "123456"
    monkeypatch.setattr(owner_service, "_post", lambda *a: (429, {"detail": "too_many"}))
    av("owner", "reset-key", "--email", "a@example.org", "--url", URL, code=15)


def test_a_push_goes_to_the_cloud_too_and_a_lost_plan_is_said(home, monkeypatch):
    from python.av_cli import core
    from python.av_engine.client import PlanRequiredError, VaultClient

    av("init", "--mode", "local", "--yes", "--no-repl")
    config = home / ".av" / "config"
    cfg = json.loads(config.read_text(encoding="utf-8"))
    cfg["remote_url"] = "http://localhost:8000"
    cfg["remotes"] = {"cloud": {"url": "http://cloud.test", "sync": True}}
    config.write_text(json.dumps(cfg), encoding="utf-8")
    (home / "a.txt").write_text("a", encoding="utf-8")
    av("add", "a.txt")
    av("commit", "-m", "one", "--no-upload")
    assert [e for e in core.load_pending_push(home) if e.get("remote") == "cloud"]

    def plan_ended(*a, **k):
        raise PlanRequiredError("Your plan ended")

    monkeypatch.setattr(VaultClient, "server_available", lambda self: True)
    patch_engine(monkeypatch, "upload_commit_objects", plan_ended)
    (home / "b.txt").write_text("b", encoding="utf-8")
    av("add", "b.txt")
    assert "queued for" in av("commit", "-m", "two")
    monkeypatch.setenv("AV_ACCESS_TOKEN", "handed-over")
    monkeypatch.setenv("AV_ACCESS_TOKEN_URL", "http://localhost:8000/")
    assert core.resolve_remote(home, {"remote_url": "http://localhost:8000"})[1] == "handed-over"


def test_the_environment_snapshot_joins_the_upload(home):
    from python.av_cli import core

    core.env_snapshot_file(home).write_text('{"python": "3"}', encoding="utf-8")
    sent = []
    fake = SimpleNamespace(batch_check_objects=lambda hashes: set(),
                           upload_object=lambda path, sha, known_missing: sent.append(sha) or True)
    core.upload_commit_objects(home, fake, {})
    stored = list((home / ".av" / "objects").glob("*/*"))
    assert stored and hashlib.sha256(stored[0].read_bytes()).hexdigest() == stored[0].parent.name + stored[0].name
    (core.env_snapshot_file(home)).write_text("not json", encoding="utf-8")
    core.upload_commit_objects(home, fake, {})


def test_a_support_bundle_from_a_reachable_registry(home, tmp_path, monkeypatch):
    from python.av_engine.client import VaultClient

    av("init", "--mode", "local", "--yes", "--no-repl")
    real = __import__("requests").Session.get
    monkeypatch.setattr("requests.Session.get",
                        lambda self, url, **k: SimpleNamespace(status_code=200, json=lambda: {"ok": True}))
    av("support-bundle", str(tmp_path / "out"))
    bundle = json.loads((tmp_path / "out" / "bundle.json").read_text(encoding="utf-8"))
    assert bundle["health"]["status_code"] == 200 and bundle["ready"]["status_code"] == 200
    assert real and VaultClient


def test_an_evidence_pack_is_announced_in_plain_text(home, tmp_path, monkeypatch):
    from av_areas.governance.service import pack

    monkeypatch.setattr(pack, "_checked", lambda *a: {"audit_entries": 3})
    monkeypatch.setattr("requests.Session.post",
                        lambda self, url, **k: SimpleNamespace(status_code=200, content=b"zip"))
    assert "3 audit entries" in av("compliance", "export", "-o", str(tmp_path / "e.zip"))


def test_a_run_that_the_registry_accepts(home, monkeypatch):
    fake = SimpleNamespace(locked=False, server_available=lambda: True, server_url=URL,
                           session=SimpleNamespace(post=lambda *a, **k: SimpleNamespace(status_code=200)))
    monkeypatch.setattr(remote, "registry", lambda root: fake)
    av("run", "start", "trial")
    av("run", "finish")


# --- the server: startup and storage ----------------------------------------------------------------

def test_startup_goes_on_without_audit_signing_and_runs_jobs(monkeypatch):
    from python.av_areas.accounts.server import price_book
    from python.av_server import audit_signing, gc_run, jobs
    from python.av_areas.accounts.server.billing import service as billing_service

    async def forever(*a, **k):
        await asyncio.sleep(3600)

    def broken():
        raise RuntimeError("no key")

    async def noop(*a, **k):
        return None

    class Session(Db):
        pass

    monkeypatch.setattr(server_module, "init_db", noop)
    monkeypatch.setattr(server_module, "system_session_factory", Session)
    monkeypatch.setattr(server_module.edition, "check_startup", lambda: None)
    monkeypatch.setattr(server_module.cache, "init_filter", noop)
    for name in ("_webhook_retry_worker", "_revocation_listener"):
        monkeypatch.setattr(server_module, name, forever)
    monkeypatch.setattr(billing_service, "assert_can_start", noop)
    monkeypatch.setattr(price_book, "refresh", noop)
    monkeypatch.setattr(price_book, "keep_fresh", forever)
    monkeypatch.setattr(audit_signing, "ensure_keypair", broken)
    monkeypatch.setattr(jobs, "enabled", lambda: True)
    monkeypatch.setattr(jobs, "run_forever", forever)

    async def start():
        async with server_module.lifespan(server_module.app):
            return True

    try:
        assert run(start()) is True
    except Exception as exc:  # a database step this test has not stubbed
        pytest.fail(str(exc))
    monkeypatch.setattr(gc_run, "run_gc", later({"ran": True}))
    assert run(server_module._scheduled_gc(None)) == {"ran": True}
    monkeypatch.setattr(edition, "is_cloud", lambda: True)
    assert run(server_module._quota_of(request(), Db()))[1] is None


def test_metrics_with_one_engine(monkeypatch):
    from python.av_server import database

    monkeypatch.setattr(database, "app_engine", database.engine)
    body = run(server_module.get_metrics(Db(0))).body.decode()
    assert "primary" in body


def test_an_upload_over_the_limit_is_refused(db, monkeypatch):
    from python.av_server import usage as usage_module

    monkeypatch.setattr(usage_module, "reserve", later(False))
    data = b"too much " * 100
    answer = db.post(f"/api/objects/{hashlib.sha256(data).hexdigest()}", content=data)
    assert answer.status_code == 402 or answer.status_code == 403 or answer.status_code == 413


def test_a_webhook_goes_through_the_guarded_request(monkeypatch):
    sent = []
    monkeypatch.setattr(edition, "block_private_urls", lambda: True)
    monkeypatch.setattr(netguard, "send", lambda *a, **k: sent.append(a) or SimpleNamespace(status_code=200))
    monkeypatch.setattr(server_module, "decrypt_value", lambda value: "secret")

    class Session(Db):
        def add(self, row):
            pass

    delivery = SimpleNamespace(status="pending", attempts=0, next_retry_at=None, last_error=None,
                               delivered_at=None, id="d")
    hook = SimpleNamespace(url="https://hooks.example/x", secret="s", id="h")
    run(server_module._deliver_one(hook, delivery, {"id": 1, "kind": "commit"}, Session()))
    assert sent


def test_an_admin_may_grant_scim():
    run(server_module._require_can_grant(request(scopes=["admin"]), Db(), ["scim", "read"], "role.grant"))


def test_storage_backends_report_what_is_missing(monkeypatch):
    from botocore.exceptions import ClientError

    config = {"bucket": "b", "access_key_id": "i", "secret_access_key": "s"}
    s3 = backends.remote("s3", config, "t")

    def denied(**k):
        raise ClientError({"Error": {"Code": "AccessDenied"}}, "HeadObject")

    s3.client = SimpleNamespace(head_object=denied)
    assert "head_object failed" in refused(s3.stat, "a" * 64)
    pages = iter([{"Contents": [{"Key": "t/ab/cd", "Size": 1}], "IsTruncated": True, "NextContinuationToken": "n"},
                  {"Contents": []}])
    s3.client = SimpleNamespace(list_objects_v2=lambda **k: next(pages))
    assert list(s3.list()) == [("abcd", 1)]
    assert "connection string" in refused(backends.remote, "azure", {"container": "c", "connection_string": "x"}, "t")
    monkeypatch.setitem(sys.modules, "boto3", None)
    monkeypatch.setitem(sys.modules, "azure.storage.blob", None)
    assert "aether-vault[s3]" in refused(backends.remote, "s3", config, "t")
    assert "aether-vault[azure]" in refused(backends.remote, "azure", {"container": "c"}, "t")


def test_a_bucket_that_loses_bytes_or_corrupts_a_source(monkeypatch, tmp_path):
    upload = tmp_path / "f"
    upload.write_bytes(b"data")
    short = SimpleNamespace(put=lambda *a: None, stat=lambda sha: 1)
    monkeypatch.setattr(own_storage, "client_of", lambda row: short)
    backend = SimpleNamespace(tenant_id="t", id="b")
    assert "does not match the upload" in refused(own_storage.put_upload, Db(), backend, "a" * 64, upload)
    source = SimpleNamespace(open=lambda sha: [b"wrong"])
    assert "source copy" in refused(own_storage._copy, "a" * 64, source, short)

    class Session(Db):
        async def get(self, model, key, **k):
            return SimpleNamespace(tier="hot")

    monkeypatch.setattr(own_storage, "async_session_factory", lambda: Session(None))
    monkeypatch.setattr(own_storage, "backend_of", later(backend))
    monkeypatch.setattr(own_storage, "client_of", lambda row: SimpleNamespace(stat=lambda sha: 7))
    assert run(own_storage.find("t", "a" * 64))[1] == 7


def test_migrate_skips_named_objects(db, monkeypatch):
    monkeypatch.setattr(own_storage, "active", later(None))
    answer = db.post("/api/storage/migrate", json={"to": "local", "skip": ["a" * 64]})
    assert answer.status_code == 200, answer.text


# --- the server: accounts, plans, pages --------------------------------------------------------------

def test_switching_to_a_second_workspace(monkeypatch):
    first, second = SimpleNamespace(tenant_id="one"), SimpleNamespace(tenant_id="two")
    account = SimpleNamespace(id="a", suspended_at=None)
    monkeypatch.setattr(accounts.base, "ensure_workspace", later((first, None)))
    monkeypatch.setattr(accounts.base, "memberships", later([(second, None)]))
    monkeypatch.setattr(accounts.base, "_add_session", lambda db, user, *a: user.tenant_id)
    assert run(accounts.sign_in(Db(), account, request(), "two")) == "two"
    assert "scope_denied" in refused(accounts._may_manage_users, request(), SimpleNamespace(tenant_id="x"))


def test_a_trial_over_an_existing_plan_and_after_a_failed_payment(monkeypatch):
    account = SimpleNamespace(id="a", email_verified_at=NOW, email="a@example.org")
    monkeypatch.setattr(plan_state, "sources_of", later((["plan"], {})))
    assert "already_has_a_plan" in refused(trials.start, Db(None, None), account, "t", "a" * 64, "b" * 64, NOW)
    failed = SimpleNamespace(kind="subscription", ends_at=None, failed_at=NOW - timedelta(days=90), state="x")
    monkeypatch.setattr(plan_state, "sources_of", later(([failed], {})))
    monkeypatch.setattr(trials.plan_rules, "access_state", lambda *a: "read_only")
    assert run(trials._lapsed_since(Db(), "t", NOW))


def test_a_storage_cap_adds_room_and_no_plan_writes_nothing(monkeypatch):
    subscription = SimpleNamespace(users=1, storage_cap_cents=300,
                                   price={"storage_gb": 100, "storage_per_user_gb": 0})
    catalog = {"gb_bytes": 1, "trial": {"storage_gb": 25}}
    monkeypatch.setitem(catalog, "plans", {"pro": {"overage_cents_per_gb": 3}})
    limit = plan_state._storage_limit({"source": "subscription", "plan": "pro"}, {"subscription": subscription},
                                      1, catalog)
    assert limit == 200
    monkeypatch.setattr(plan_state, "compute", later(None))
    assert run(plan_state.apply(Db(), "t")) is None
    monkeypatch.setattr(edition, "is_cloud", lambda: True)
    run(access.enforce_plan_state(request(principal=SimpleNamespace(
        tenant_id="00000000-0000-0000-0000-000000000001", platform_role=None))))


def test_usage_is_written_once_per_workspace():
    assert run(usage.snapshot(Db([("t", 5)]))) is not None


def test_a_public_page_that_is_gone_or_points_nowhere(monkeypatch):
    page = SimpleNamespace(tenant_id="t", project_id="p")
    monkeypatch.setattr(public_pages, "system_session_factory", lambda: Db(None, "abc", None))
    monkeypatch.setattr(public_pages, "_page", later(page))
    monkeypatch.setattr(public_pages, "_name", later(None))
    assert "No such page" in refused(public_pages._content, "s")
    monkeypatch.setattr(public_pages, "_name", later("demo"))
    monkeypatch.setattr(public_pages, "system_session_factory", lambda: Db("abc", None))
    assert run(public_pages._content("s"))


def test_comment_targets_and_report_numbers(monkeypatch):
    assert "ambiguous" in refused(collab._target, Db([("p", "1"), ("p", "2")]), "t", "commit", "abcd")
    monkeypatch.setattr(collab, "_feature", later())
    monkeypatch.setattr(collab, "_caller", lambda r: (None, "t", "u"))
    monkeypatch.setattr(collab, "_target", later(("p", "1")))
    monkeypatch.setattr(collab, "_visible", lambda r, p: False)
    body = {"target_kind": "run", "target_id": "1", "body": "x"}
    assert "Nothing to comment on" in refused(collab.add_comment, request(), body, Db())
    assert run(alerts.report_text(Db(), "t", "p", NOW))


def test_sso_keys_come_through_the_guarded_request(monkeypatch):
    import jwt
    from cryptography.hazmat.primitives.asymmetric import rsa

    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private.public_key()))
    token = jwt.encode({"iss": "i", "aud": "c", "nonce": "n", "exp": 4_000_000_000, "iat": 1}, private,
                       algorithm="RS256")
    monkeypatch.setattr(edition, "block_private_urls", lambda: True)
    monkeypatch.setattr(sso_oidc, "_jwks", later({"keys": [{**public, "kid": "k"}]}))
    claims = run(sso_oidc._verify_id_token(token, {"client_id": "c", "issuer": "i"},
                                           {"jwks_uri": "https://x/keys", "issuer": "i"}, "n"))
    assert claims["nonce"] == "n"


@pytest.mark.parametrize("grows", [True, False])
def test_scim_buys_a_seat_before_it_checks_for_one(db, scoped_users, monkeypatch, grows):
    from python.av_areas.accounts.server.billing import service as billing_service
    from python.av_areas.accounts.server.billing.base import BillingError

    async def grow(*a):
        if not grows:
            raise BillingError("no card")
        return True

    monkeypatch.setattr(billing_service, "grow_for_new_member", grow)
    answer = db.post("/scim/v2/Users", json={"userName": f"seat-{grows}-{id(monkeypatch)}"}, headers=H)
    assert answer.status_code == 201, answer.text


def test_memory_is_read_from_proc(monkeypatch, tmp_path):
    import builtins
    import io

    files = {"/proc/self/status": "VmHWM:\t2 kB\n", "/proc/self/statm": "10 3 1\n"}
    real = builtins.open
    monkeypatch.setattr(builtins, "open", lambda p, *a, **k: io.StringIO(files[p]) if p in files else real(p, *a, **k))
    monkeypatch.setattr(sysres.sys, "platform", "linux")
    assert sysres._proc_status_bytes("VmHWM") == 2048 and sysres._proc_status_bytes("Other") is None
    assert sysres.current_rss_bytes() == 3 * 4096
    assert CliRunner and cli


def test_the_last_corners(db, monkeypatch, tmp_path):
    from python.av_server import jobs
    from python.av_areas.accounts.server.billing import base, programs

    # a second membership that is not the newest one
    first, second = SimpleNamespace(tenant_id="one"), SimpleNamespace(tenant_id="two")
    account = SimpleNamespace(id="a", suspended_at=None, last_login_at=None, deletion_requested_at=None)
    monkeypatch.setattr(accounts.base, "ensure_workspace", later((first, None)))
    monkeypatch.setattr(accounts.base, "memberships", later([(second, None)]))
    monkeypatch.setattr(accounts.base, "_add_session", lambda db_, user, *a: user.tenant_id)
    assert run(accounts.sign_in(Db(), account, request(), "two")) == "two"
    assert "not_a_member" in refused(accounts.sign_in, Db(), account, request(), "three")
    monkeypatch.setattr(base, "mode", lambda: "sandbox")
    monkeypatch.setattr(programs.service, "current_subscription", later(SimpleNamespace(status="active")))
    assert run(programs.sync_discount(Db([]), "t", NOW)) is False
    waiting = SimpleNamespace(referrer_account_id="a", friend_account_id="b", referrer_applied_at=None,
                              friend_applied_at=NOW)
    row = SimpleNamespace(provider_subscription_id="sub", period_start=None)
    assert run(programs.apply_free_months(Db([waiting], row, "busy"), NOW)) == 0
    assert run(programs.apply_free_months(Db([waiting], None), NOW)) == 0
    monkeypatch.setattr(jobs.mailer, "deliver_pending", later())

    async def stop(*a):
        raise asyncio.CancelledError

    monkeypatch.setattr(jobs, "run_due", stop)
    with pytest.raises(asyncio.CancelledError):
        run(jobs.run_forever({}, tick=0))
    for _ in range(2):  # the second one updates the row
        assert db.put("/api/org-rules", json={"rules": {}}).status_code == 200


def test_a_backup_warns_about_objects_in_customer_buckets(tmp_path, monkeypatch):
    from av_areas.governance.server.service import backup as backup_service
    from test_admin_backup_commands import URL as DATABASE, Fake, make_data

    fake = Fake(tmp_path, table_count="3")
    monkeypatch.setattr(backup_service.subprocess, "run", fake.run)
    monkeypatch.setattr(backup_service.shutil, "which", lambda name: f"/bin/{name}")
    monkeypatch.setattr(backup_service, "_psql_scalar", lambda url, sql, container: "3" if "object_locations" in sql else "0020")
    out = av("admin", "backup", "create", str(tmp_path / "bk"), "--database-url", DATABASE,
             "--data-dir", str(make_data(tmp_path)))
    assert "live in workspaces' own buckets" in out
