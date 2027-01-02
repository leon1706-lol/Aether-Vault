"""`av owner launch-check`: the gate before real money."""
from pathlib import Path
import os
import time

from click.testing import CliRunner

from test_accounts import api, bearer, inbox, sql  # noqa: F401
from test_owner_support import av, owner_login, set_owner, two_step, wired  # noqa: F401
from test_server import client, db, server_module, tenancy_enforced  # noqa: F401
from test_trial_and_jobs import cloud  # noqa: F401
from python.av_areas.accounts.command import owner as cmd_owner  # noqa: E402
from python.av_areas.accounts.service import owner_key  # noqa: E402
from python.av_areas.system.service import docs_sync  # noqa: E402
from python.av_cli.main import cli  # noqa: E402
from python.av_areas.accounts.server import launch_check  # noqa: E402

READY = {"AV_PUBLIC_URL": "https://vault.example.com", "AV_STRIPE_SECRET_KEY": "sk_" + "live_x",
         "AV_STRIPE_WEBHOOK_SECRET": "s", "AV_TENANCY_ENFORCE": "1", "AV_CAS_ISOLATION": "isolated"}
FACTS = {"cloud": True, "database_url": "postgresql://u:secret@db/x", "app_database_url": "postgresql://a:other@db/x",
         "mail_error": None, "restore_age_days": 1.0, "without_two_step": [], "public_license_keys": 1}
CONFIRMED = {"legal": True, "vat": True, "license_key_backup": True}


def failed(env=READY, facts=FACTS, confirmed=CONFIRMED, gaps=()):
    return {c["id"] for c in launch_check.evaluate(env, facts, confirmed, list(gaps)) if not c["ok"]}


def test_a_ready_server_passes_and_each_missing_piece_is_named(tmp_path):
    key = tmp_path / "audit.pem"
    key.write_text("k")
    env = {**READY, "AV_AUDIT_SIGNING_KEY_PATH": str(key)}
    assert failed(env) == set()
    assert failed({**env, "AV_PUBLIC_URL": "http://localhost:8000"}) == {"https", "domain"}
    for address in ("https://10.0.0.1", "https://intranet", "https://vault.local"):
        assert failed({**env, "AV_PUBLIC_URL": address}) == {"domain"}
    assert failed({**env, "AV_STRIPE_SECRET_KEY": "sk_test_x"}) == {"payment_keys"}
    paddle = {**env, "AV_BILLING_PROVIDER": "paddle"}
    assert failed(paddle) == {"payment_keys"}
    assert failed({**paddle, "AV_PADDLE_API_KEY": "pdl_" + "live_x", "AV_PADDLE_WEBHOOK_SECRET": "s",
                   "AV_PADDLE_PRODUCT_ID": "p"}) == set()
    assert failed(env, {**FACTS, "mail_error": "down", "restore_age_days": None, "without_two_step": ["a"],
                        "public_license_keys": 0}) == {"mail", "restore_test", "two_step", "license_keys"}
    assert failed(env, {**FACTS, "restore_age_days": 31}) == {"restore_test"}
    assert failed(env, {**FACTS, "cloud": False, "app_database_url": None}) == {"isolation", "auth_required"}
    assert failed(env, {**FACTS, "database_url": "postgresql://av_user:av_password@db/x"}) == {"passwords"}
    assert failed(env, {**FACTS, "app_database_url": "postgresql://av_app:av_app_password@db/x"}) == {"passwords"}
    assert failed(env, {**FACTS, "cloud": False}) == {"isolation", "auth_required"}
    assert failed({**env, "AV_REQUIRE_AUTH": "1"}, {**FACTS, "cloud": False}) == {"isolation"}
    assert failed(env, confirmed={}) == {"vat", "legal", "license_keys"}
    assert failed(env, gaps=["name"]) == {"legal"}
    assert failed({**env, "AV_AUDIT_SIGNING_KEY_PATH": str(tmp_path / "none")}) == {"audit_signing"}


def test_the_restore_marker_is_dated(tmp_path):
    assert launch_check._restore_age_days(tmp_path) is None
    marker = tmp_path / launch_check.RESTORE_MARKER
    marker.touch()
    os.utime(marker, (time.time() - 86400 * 2,) * 2)
    assert 1.9 < launch_check._restore_age_days(tmp_path) < 2.1


def test_the_command_reports_every_check_and_stores_the_result(wired, inbox, monkeypatch):  # noqa: F811
    key_file = wired / "key.txt"
    av("owner", "init", "--email", "boss@example.org", "--direct", "--key-file", str(key_file))
    assert owner_key.read(key_file)
    two_step()
    av("owner", "login", "--email", "boss@example.org", "--url", "https://testserver", "--key-file", str(key_file))
    monkeypatch.setattr(cmd_owner, "_legal_gaps", lambda: ["name"])
    result = av("owner", "launch-check", "--legal-reviewed", "--vat-reviewed", code=15)
    checks = {c["id"]: c for c in result["error"]["data"]["checks"]} if "data" in result["error"] else \
        {c["id"]: c for c in result["data"]["checks"]}
    assert checks["mail"]["ok"] and not checks["legal"]["ok"] and "name" in checks["legal"]["detail"]
    assert sql("SELECT data->>'passed' FROM price_book WHERE key = 'launch_check'")[0][0] == "false"
    text = CliRunner().invoke(cli, ["owner", "launch-check"])
    assert text.exit_code == 15 and "NO  payment_keys" in text.output

    passing = [{"id": "https", "ok": True, "detail": "d"}]
    monkeypatch.setattr(launch_check, "evaluate", lambda *args: passing)
    monkeypatch.setattr(launch_check.mailer, "_send", lambda *args: (_ for _ in ()).throw(OSError("no")))
    assert av("owner", "launch-check")["data"]["passed"] is True
    assert sql("SELECT data->>'passed' FROM price_book WHERE key = 'launch_check'")[0][0] == "true"
    assert "All checks passed" in CliRunner().invoke(cli, ["owner", "launch-check"]).output
    monkeypatch.setattr(launch_check.mailer, "configured", lambda: False)
    assert av("owner", "launch-check")["data"]["passed"] is True


def test_legal_gaps_come_from_the_checkout(monkeypatch):
    monkeypatch.chdir(Path(__file__).resolve().parents[1])  # another test may have left the process elsewhere
    assert "name" in cmd_owner._legal_gaps()

    def outside(start=None):
        raise docs_sync.NotACheckout("no")

    monkeypatch.setattr(docs_sync, "find_root", outside)
    assert cmd_owner._legal_gaps() == []
