"""A signed license key: checked offline, then redeemed on the server it pays for."""
from __future__ import annotations

import contextlib
import os
from datetime import datetime, timezone
from pathlib import Path

from av_core import license_check
from av_core.errors import AVError
from av_engine import account_api, accounts_store, fsutil, remote
from av_engine.device import device_hashes

from .. import contracts


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _stored() -> Path:
    return fsutil.USER_CONFIG_DIR / "license.key"


def _describe(found: dict) -> dict:
    return {"license_id": found["id"], "firm": found["firm"], "plan": found["plan"], "users": found["users"],
            "starts": found["start"], "ends": found["end"], "device_bound": bool(found.get("device"))}


def _server(context, command: str, method: str, route: str, body: dict | None, required: bool):
    """The call on the active account's server, or with `--server` on this repository's registry."""
    data = accounts_store.load()
    active = data["accounts"].get(data.get("active") or "")
    if active and active["kind"] == "server":
        _, entry, token = account_api.account_token(None, command)
        return account_api.call(entry["url"], method, route, token=token, json_body=body, command=command)
    repo_root = context.root or context.extra.get("repo", lambda: None)()
    if required and repo_root is not None:
        return remote.administer(remote.registry(repo_root), method, route, what=command, json=body)
    if required:
        raise AVError("validation", "Sign in with `av account add`, or run this inside a repository.")
    return None


def install(request: contracts.InstallLicense, context) -> dict:
    key = request.key
    if os.path.isfile(key):
        key = Path(key).read_text(encoding="utf-8").strip()
    hashes = device_hashes()
    try:
        found = license_check.verify(key, utcnow(), (hashes["machine_hash"], hashes["mac_hash"]))
    except license_check.LicenseError as exc:
        raise AVError("validation", f"This license key was refused: {exc}.", {"reason": exc.reason}) from None
    path = _stored()
    path.parent.mkdir(parents=True, exist_ok=True)
    fsutil.atomic_write_text(path, key + "\n")
    with contextlib.suppress(OSError):
        os.chmod(path, 0o600)
    redeemed = None
    if not request.local_only:
        body = {"key": key, **{name: value for name, value in hashes.items() if value}}
        redeemed = _server(context, "license install", "POST", "/api/licenses/redeem", body, request.use_server)
    return {**_describe(found), "redeemed": redeemed is not None}


def show(request: contracts.Nothing, context) -> dict:
    path = _stored()
    if not path.exists():
        raise AVError("validation", "No license installed.")
    try:
        found = license_check.read(path.read_text(encoding="utf-8").strip())
    except license_check.LicenseError as exc:
        raise AVError("validation", f"The stored license key is not valid: {exc}.") from None
    now = utcnow()
    state = "expired" if now >= found["ends_at"] else "not_yet_valid" if now < found["starts_at"] else "valid"
    return {**_describe(found), "state": state}


def remove(request: contracts.RemoveLicense, context) -> dict:
    path = _stored()
    if not path.exists():
        raise AVError("validation", "No license installed.")
    license_id = None
    try:
        license_id = license_check.read(path.read_text(encoding="utf-8").strip())["id"]
    except license_check.LicenseError:
        pass
    if request.use_server and license_id:
        _server(context, "license remove", "DELETE", f"/api/licenses/{license_id}", None, True)
    path.unlink()
    return {"removed": license_id}
