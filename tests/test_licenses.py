"""License keys: signed offline, refused when altered, early, late or on another computer, redeemed on a server."""
import json
from datetime import datetime, timedelta, timezone

import pytest
from click.testing import CliRunner

from test_accounts import api, bearer, inbox, sql  # noqa: F401
from test_server import client, db, server_module, tenancy_enforced  # noqa: F401
from test_trial_and_jobs import cloud, member  # noqa: F401
from python.av_engine import fsutil  # noqa: E402
from python.av_cli.main import cli  # noqa: E402
from python.av_areas.accounts.server import licenses  # noqa: E402
from python.av_server import plan_state  # noqa: E402

from av_core import license_check  # noqa: E402  -- the module the CLI imports


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


@pytest.fixture
def signer(tmp_path, monkeypatch):
    """A throwaway signing key that both the CLI and the server accept."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from python.av_core import license_check as server_check

    monkeypatch.setattr(fsutil, "USER_CONFIG_DIR", tmp_path / "home")
    keys = tmp_path / "license_keys.json"
    keys.write_text("{}\n", encoding="utf-8")
    monkeypatch.setattr(license_check, "KEYS_PATH", keys)
    monkeypatch.setattr(server_check, "KEYS_PATH", keys)
    private = Ed25519PrivateKey.generate()
    public = private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()
    keys.write_text(json.dumps({"test": public}), encoding="utf-8")

    def make(license_id="lic-1", plan="team", users=3, start=-1, days=30, device=None, kid="test", key=private):
        begin = now() + timedelta(days=start)
        return license_check.sign(license_check.build_payload(
            key_id=kid, license_id=license_id, firm="Acme", plan=plan, users=users, features=[], start=begin,
            end=begin + timedelta(days=days), device=device), key)

    make.private = private
    return make


def refused(key, devices=()):
    with pytest.raises(license_check.LicenseError) as error:
        license_check.verify(key, now(), devices)
    return error.value.reason


def test_what_is_refused(signer):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    good = signer()
    assert license_check.verify(good, now())["firm"] == "Acme"
    prefix, body, signature = good.split(".")
    other = signer(users=99).split(".")[1]
    assert refused(f"{prefix}.{other}.{signature}") == "bad_signature"
    assert refused(signer(key=Ed25519PrivateKey.generate())) == "bad_signature"
    assert refused(signer(kid="nobody")) == "unknown_key"
    for broken in ("", "AVLIC1.x", f"AVLIC2.{body}.{signature}", f"{prefix}.!!!.{signature}", f"{prefix}.e30.{signature}"):
        assert refused(broken) == "malformed", broken
    assert refused(signer(days=400)) == "too_long"
    assert refused(signer(start=2)) == "not_yet_valid"
    assert refused(signer(start=-40)) == "expired"
    assert refused(signer(device="a" * 64), ("b" * 64,)) == "wrong_device"
    assert license_check.verify(signer(device="a" * 64), now(), ("x", "a" * 64))


def test_a_key_is_redeemed_once_per_workspace_and_can_be_revoked(cloud, signer):  # noqa: F811
    one = member(cloud, "one@example.org", verified=False)

    def redeem(tokens, key, **extra):
        plan_state.forget()
        return cloud.post("/api/licenses/redeem", json={"key": key, **extra}, headers=bearer(tokens))

    assert redeem(one, signer()).json()["detail"]["error"] == "email_not_verified"
    sql("UPDATE accounts SET email_verified_at = now()")
    expired = redeem(one, signer(start=-40))
    assert expired.status_code == 422 and expired.json()["detail"] == {"error": "invalid_license", "reason": "expired"}
    gold = redeem(one, signer(plan="gold"))
    assert gold.status_code == 422
    for length, error in ((4000, "invalid_license"), (4001, "invalid_field")):
        assert redeem(one, "x" * length).json()["detail"]["error"] == error
    assert redeem(one, signer(plan="gold")).json()["detail"]["reason"] == "malformed"
    bound = signer("lic-device", device="a" * 64)
    assert redeem(one, bound).json()["detail"]["reason"] == "wrong_device"
    assert redeem(one, bound, machine_hash="a" * 64).status_code == 200
    assert redeem(one, signer()).status_code == 200
    assert redeem(one, signer()).status_code == 200  # the same key again changes nothing
    long_name = license_check.sign(license_check.build_payload(
        key_id="test", license_id="lic-long", firm="F" * 300, plan="team", users=1, features=[],
        start=now() - timedelta(days=1), end=now() + timedelta(days=5)), signer.private)
    assert redeem(one, long_name).json()["firm"] == "F" * 200
    assert cloud.delete("/api/licenses/lic-long", headers=bearer(one)).status_code == 200
    me = cloud.get("/api/account/me", headers=bearer(one)).json()
    assert me["workspaces"][0]["plan"] == "team"
    listed = cloud.get("/api/licenses", headers=bearer(one)).json()
    assert {row["license_id"] for row in listed} == {"lic-1", "lic-device"}
    two = member(cloud, "two@example.org")
    taken = redeem(two, signer())
    assert (taken.status_code, taken.json()["detail"]["error"]) == (409, "license_in_use")
    assert cloud.delete("/api/licenses/lic-1", headers=bearer(two)).status_code == 404
    assert cloud.delete("/api/licenses/lic-device", headers=bearer(one)).status_code == 200
    assert cloud.post("/api/licenses/revoke", json={"license_id": "lic-1"}, headers=bearer(one)).status_code == 403
    sql("UPDATE accounts SET platform_role = 'admin' WHERE email = 'one@example.org'")
    admin = cloud.post("/api/account/login", json={"login": "one@example.org", "password": "correct horse battery"})
    assert admin.status_code == 200, admin.text
    sql("UPDATE accounts SET totp_secret = 'x', totp_enabled_at = now() WHERE email = 'one@example.org'")
    answer = cloud.post("/api/licenses/revoke", json={"license_id": "lic-1"}, headers=bearer(admin.json()))
    assert answer.json() == {"revoked": "lic-1", "workspaces": 1}
    refused = redeem(admin.json(), signer())
    assert refused.status_code == 422 and refused.json()["detail"]["reason"] == "revoked"
    assert sql("SELECT count(*) FROM licenses WHERE revoked_at IS NOT NULL")[0][0] == 1  # no other key went with it
    for license_id, field_error in (("a" * 64, 200), ("a" * 65, 422)):
        answer = cloud.post("/api/licenses/revoke", json={"license_id": license_id}, headers=bearer(admin.json()))
        assert answer.status_code == field_error, answer.text
    assert cloud.post("/api/licenses/revoke", json={"license_id": "no good"}, headers=bearer(admin.json())).status_code == 422


def test_a_paying_workspace_downloads_a_key_for_its_own_server(cloud, signer, tmp_path, monkeypatch):  # noqa: F811
    from cryptography.hazmat.primitives import serialization

    tokens = member(cloud, "one@example.org")
    download = lambda: cloud.post("/api/licenses/download", headers=bearer(tokens))  # noqa: E731
    none = download()
    assert (none.status_code, none.json()["detail"]["error"]) == (409, "no_subscription")
    sql("INSERT INTO subscriptions (id, tenant_id, provider, plan, status, users, price, discount_percent, period_end,"
        f" created_at) VALUES ('s1', '{tokens['workspace']}', 'stripe', 'team', 'active', 2, '{{}}', 0,"
        " now() + interval '10 days', now())")
    plan_state.forget()
    unsigned = download()
    assert (unsigned.status_code, unsigned.json()["detail"]["error"]) == (503, "license_signing_not_configured")
    pem = tmp_path / "sign.pem"
    pem.write_bytes(signer.private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                 serialization.NoEncryption()))
    monkeypatch.setenv("AV_LICENSE_SIGNING_KEY", str(pem))
    body = download().json()
    found = license_check.verify(body["key"], now())
    assert found["plan"] == "team" and found["users"] == 2
    paid_until = sql("SELECT period_end FROM subscriptions")[0][0]
    assert abs((found["ends_at"] - paid_until) - timedelta(days=14)) < timedelta(seconds=2)
    assert abs((now() - found["starts_at"]) - timedelta(minutes=5)) < timedelta(seconds=45)
    assert licenses.signing_key() is not None


def test_owner_issues_and_the_computer_installs(signer, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # not inside a repository
    run = CliRunner()
    invoke = lambda *args: run.invoke(cli, ["--output", "json", *args])  # noqa: E731
    data = lambda result: json.loads(result.output)["data"]  # noqa: E731
    assert invoke("owner", "license", "issue", "--firm", "Acme").exit_code == 15  # no signing key yet
    assert invoke("license", "show").exit_code == 15
    assert invoke("license", "remove").exit_code == 15
    made = data(invoke("owner", "license-keygen"))
    assert made["key_id"] in license_check.public_keys()
    assert invoke("owner", "license", "issue", "--firm", "Acme", "--trial").exit_code == 15
    issued = data(invoke("owner", "license", "issue", "--firm", "Acme", "--users", "3"))
    assert invoke("license", "install", issued["key"] + "x").exit_code == 15
    installed = data(invoke("license", "install", issued["key"]))
    assert installed["plan"] == "team" and installed["redeemed"] is False
    keyfile = tmp_path / "key.txt"
    keyfile.write_text(issued["key"], encoding="utf-8")
    assert "Stored on this computer only" in run.invoke(cli, ["license", "install", str(keyfile)]).output
    assert data(invoke("license", "show"))["state"] == "valid"
    assert "valid" in run.invoke(cli, ["license", "show"]).output
    assert data(invoke("owner", "license", "list"))["licenses"][0]["revoked"] is False
    assert invoke("owner", "license", "revoke", issued["license_id"]).exit_code == 0
    assert "REVOKED" in run.invoke(cli, ["owner", "license", "list"]).output
    assert invoke("owner", "license", "revoke", "lic-unknown").exit_code == 15
    assert invoke("license", "remove").exit_code == 0
    trial = data(invoke("owner", "license", "issue", "--firm", "Acme", "--trial", "--device", "c" * 64))
    assert invoke("license", "install", trial["key"]).exit_code == 15  # not this computer
    assert invoke("license", "install", issued["key"], "--server").exit_code == 15  # not in a repository
