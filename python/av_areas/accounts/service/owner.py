"""What only the owner of Aether-Vault does: the admin key, staff roles and license signing."""
from __future__ import annotations

import contextlib
import json
import os
import secrets
import time
from datetime import timedelta
from pathlib import Path

from av_core import license_check, pricing
from av_core.errors import AVError
from av_engine import account_api, accounts_store, fsutil
from av_engine.device import device_hashes

from .. import contracts
from . import owner_key
from .license import utcnow

LOCAL_URL = "http://localhost:8000"


def owner_dir() -> Path:
    path = fsutil.USER_CONFIG_DIR / "owner"
    path.mkdir(parents=True, exist_ok=True)
    return path


def ledger() -> dict:
    try:
        return json.loads((owner_dir() / "licenses.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def _save_ledger(data: dict) -> None:
    fsutil.atomic_write_json(owner_dir() / "licenses.json", data)


def _signing_key():
    """(key id, private key): the newest key file whose public half the package knows."""
    from cryptography.hazmat.primitives import serialization

    known = license_check.public_keys()
    for path in sorted(owner_dir().glob("license-*.key"), key=lambda p: p.stat().st_mtime, reverse=True):
        key_id = path.stem.removeprefix("license-")
        if key_id in known:
            return key_id, serialization.load_pem_private_key(path.read_bytes(), password=None)
    raise AVError("validation", "No license signing key: run `av owner license-keygen` once.")


def keygen(request: contracts.Nothing, context) -> dict:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    key_id = f"k{utcnow():%Y%m}-{secrets.token_hex(3)}"
    private = Ed25519PrivateKey.generate()
    path = owner_dir() / f"license-{key_id}.key"
    with open(path, "xb") as handle:
        handle.write(private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    with contextlib.suppress(OSError):
        os.chmod(path, 0o600)
    public = private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()
    keys = {**license_check.public_keys(), key_id: public}
    license_check.KEYS_PATH.write_bytes((json.dumps(keys, indent=2, sort_keys=True) + "\n").encode())
    return {"key_id": key_id, "private_key": str(path)}


def issue(request: contracts.IssueLicense, context) -> dict:
    days = request.days
    if request.trial:
        if not request.device:
            raise AVError("validation", "--trial needs --device HASH (`av device id`).")
        days = pricing.load_catalog()["trial"]["days"]
    key_id, private = _signing_key()
    start = utcnow() - timedelta(minutes=5)
    payload = license_check.build_payload(
        key_id=key_id, license_id=f"lic-{secrets.token_hex(8)}", firm=request.firm, plan=request.plan,
        users=request.users, features=pricing.features_of(request.plan), start=start,
        end=start + timedelta(days=days), device=request.device)
    key = license_check.sign(payload, private)
    data = ledger()
    data[payload["id"]] = {"firm": request.firm, "plan": request.plan, "users": request.users, "ends": payload["end"],
                           "trial": request.trial, "revoked": False}
    _save_ledger(data)
    return {"license_id": payload["id"], "key": key, "ends": payload["end"]}


def licenses(request: contracts.Nothing, context) -> dict:
    return {"licenses": [{"license_id": key, **value}
                         for key, value in sorted(ledger().items(), key=lambda kv: kv[1]["ends"])]}


def revoke_license(request: contracts.OneLicense, context) -> dict:
    data = ledger()
    license_id = request.license_id
    if license_id in data:
        data[license_id]["revoked"] = True
        _save_ledger(data)
    stored = accounts_store.load()
    active = stored["accounts"].get(stored.get("active") or "")
    server = None
    if active and active["kind"] == "server":
        _, entry, token = account_api.account_token(None, "owner license revoke")
        server = account_api.call(entry["url"], "POST", "/api/licenses/revoke", token=token,
                                  json_body={"license_id": license_id}, command="owner license revoke")
    if license_id not in data and server is None:
        raise AVError("validation", "No such license here; sign in to the server to revoke it there.")
    return {"license_id": license_id, "server": server is not None}


# --- the admin key ---------------------------------------------------------

def server_url(url: str | None) -> str:
    if url:
        return url.rstrip("/")
    stored = accounts_store.load()
    active = stored["accounts"].get(stored.get("active") or "")
    return active["url"] if active and active.get("url") else LOCAL_URL


def _post(url: str, path: str, body: dict) -> tuple[int, dict]:
    status, answer = account_api.post_open(url, path, body)
    if status == 404:
        raise AVError("validation", "The server has no accounts switched on: set AV_ACCOUNTS=1 there.")
    return status, answer


def _error_of(body: dict) -> str:
    detail = body.get("detail") if isinstance(body, dict) else None
    return detail.get("error", "refused") if isinstance(detail, dict) else str(detail or "refused")


def _refused(code: str, answer: dict) -> AVError:
    return AVError(code, _error_of(answer).replace("_", " "), {"reason": _error_of(answer)})


def _key_file(named: str | None) -> Path:
    return Path(named) if named else owner_key.default_path()


def stored_key(key_file: str | None) -> str | None:
    return owner_key.read(_key_file(key_file))


def init(request: contracts.OwnerInit, context) -> dict:
    email = request.email.strip().lower()
    owner_key.install_on_server(email, request.key, request.container, device_hashes())
    return {"key_file": str(owner_key.save(_key_file(request.key_file), email, request.key))}


def login(request: contracts.OwnerLogin, context) -> dict:
    """`context.extra["ask_code"]()` is asked for the mailed code when the server does not know this computer."""
    url, email = server_url(request.url), request.email.strip().lower()
    key = stored_key(request.key_file) if request.key is None else request.key
    if not key:
        raise AVError("validation", "No key: set AV_OWNER_KEY or give --key-file.")
    body = {"email": email, "key": key, **{k: v for k, v in device_hashes().items() if v}}
    if request.totp:
        body["totp"] = request.totp
    if request.code:
        body["code"] = request.code
    status, answer = _post(url, "/api/account/owner-login", body)
    if status == 401 and _error_of(answer) == "device_code_required":
        code = context.extra.get("ask_code", lambda: "")()
        if not code:
            raise AVError("login_required", "A code was mailed to you: repeat with AV_OWNER_CODE set.",
                          {"reason": "device_code_required"})
        status, answer = _post(url, "/api/account/owner-login", {**body, "code": code})
    if status != 200:
        raise _refused("auth_failed", answer)
    name, _ = account_api.store_sign_in(url, answer)
    return {"account": name, "url": url, "two_step_setup_required": answer.get("two_step_setup_required", False)}


def reset_key(request: contracts.ResetOwnerKey, context) -> dict:
    email = request.email.strip().lower()
    if request.local_only:
        owner_key.install_on_server(email, request.key, request.container, device_hashes())
    else:
        url = server_url(request.url)
        status, answer = _post(url, "/api/account/owner-reset/request", {"email": email})
        if status != 200:
            raise _refused("validation", answer)
        body = {"reset_id": answer["reset_id"], "new_key": request.key}
        if not request.wait_approval:
            body["code"] = context.extra.get("ask_code", lambda: "")()
        deadline = time.time() + (600 if request.wait_approval else 0)
        while True:
            status, answer = _post(url, "/api/account/owner-reset/finish", body)
            if status == 200 or _error_of(answer) != "approval_required" or time.time() >= deadline:
                break
            time.sleep(5)
        if status != 200:
            raise _refused("auth_failed", answer)
    return {"key_file": str(owner_key.save(_key_file(request.key_file), email, request.key))}


# --- staff and the launch check ---------------------------------------------

def _admin_call(command: str, method: str, path: str, body: dict | None = None):
    _, entry, token = account_api.account_token(None, command)
    return account_api.call(entry["url"], method, path, token=token, json_body=body, command=command)


def grant(request: contracts.GrantRole, context) -> dict:
    return _admin_call("owner grant", "POST", "/api/platform/staff", {"email": request.email, "role": request.role})


def revoke_role(request: contracts.OneEmail, context) -> dict:
    return _admin_call("owner revoke", "POST", "/api/platform/staff/revoke", {"email": request.email})


def launch_check(request: contracts.LaunchCheck, context) -> dict:
    body = {"confirmed": {"legal": request.legal_reviewed, "vat": request.vat_reviewed,
                          "license_key_backup": request.license_key_backed_up},
            "legal_gaps": list(request.legal_gaps)}
    return _admin_call("owner launch-check", "POST", "/api/platform/launch-check", body)


def staff(request: contracts.Nothing, context) -> dict:
    return {"staff": _admin_call("owner list", "GET", "/api/platform/staff")}
