"""av license — a signed license key: checked offline, then redeemed on the server it pays for."""
import contextlib
import os
from pathlib import Path

from .core import *  # noqa: F401,F403
from .core import current_output_mode, emit_json, fail, find_repo_root
from av_engine import fsutil
from av_engine import accounts_store
from . import account_api
from .device import device_hashes


def _stored() -> Path:
    return fsutil.USER_CONFIG_DIR / "license.key"


def _describe(found: dict) -> dict:
    return {"license_id": found["id"], "firm": found["firm"], "plan": found["plan"], "users": found["users"],
            "starts": found["start"], "ends": found["end"], "device_bound": bool(found.get("device"))}


def _server(command: str, method: str, route: str, body: dict | None, required: bool):
    """The call on the active account's server, or with `--server` on this repository's registry."""
    data = accounts_store.load()
    active = data["accounts"].get(data.get("active") or "")
    if active and active["kind"] == "server":
        _, entry, token = account_api.account_token(None, command)
        return account_api.call(entry["url"], method, route, token=token, json_body=body, command=command)
    repo_root = find_repo_root()
    if required and repo_root is not None:
        from . import admin_http

        return admin_http.call(repo_root, command, method, route, json_body=body)
    if required:
        fail(None, "validation", "Sign in with `av account add`, or run this inside a repository.", command=command)
    return None


@click.group(name="license")
def license_() -> None:
    """License keys."""


@license_.command(name="install")
@click.argument("key")
@click.option("--local", "local_only", is_flag=True, help="Only store it here; do not redeem it on a server.")
@click.option("--server", "use_server", is_flag=True, help="Redeem it on this repository's registry.")
def install(key: str, local_only: bool, use_server: bool) -> None:
    """Check KEY (or a file holding it) and redeem it."""
    from av_server import license_check

    if os.path.isfile(key):
        key = Path(key).read_text(encoding="utf-8").strip()
    hashes = device_hashes()
    try:
        found = license_check.verify(key, utcnow(), (hashes["machine_hash"], hashes["mac_hash"]))
    except license_check.LicenseError as exc:
        fail(None, "validation", f"This license key was refused: {exc}.", command="license install",
             data={"reason": exc.reason})
    path = _stored()
    path.parent.mkdir(parents=True, exist_ok=True)
    fsutil.atomic_write_text(path, key + "\n")
    with contextlib.suppress(OSError):
        os.chmod(path, 0o600)
    redeemed = None
    if not local_only:
        body = {"key": key, **{name: value for name, value in hashes.items() if value}}
        redeemed = _server("license install", "POST", "/api/licenses/redeem", body, use_server)
    result = {**_describe(found), "redeemed": redeemed is not None}
    if current_output_mode() == "json":
        emit_json(None, "license install", data=result)
        return
    click.secho(f"License for {result['firm']}: {result['plan']}, {result['users']} user(s), until {result['ends'][:10]}."
                + ("" if redeemed is not None else " Stored on this computer only."), fg="green")


@license_.command(name="show")
def show() -> None:
    """The license stored on this computer."""
    from av_server import license_check

    path = _stored()
    if not path.exists():
        fail(None, "validation", "No license installed.", command="license show")
    key = path.read_text(encoding="utf-8").strip()
    try:
        found = license_check.read(key)
    except license_check.LicenseError as exc:
        fail(None, "validation", f"The stored license key is not valid: {exc}.", command="license show")
    now = utcnow()
    state = "expired" if now >= found["ends_at"] else "not_yet_valid" if now < found["starts_at"] else "valid"
    result = {**_describe(found), "state": state}
    if current_output_mode() == "json":
        emit_json(None, "license show", data=result)
        return
    click.echo(f"{result['firm']}: {result['plan']}, {result['users']} user(s), {state}, until {result['ends'][:10]}")


@license_.command(name="remove")
@click.option("--server", "use_server", is_flag=True, help="Also remove it from this repository's registry.")
def remove(use_server: bool) -> None:
    """Forget the stored license."""
    from av_server import license_check

    path = _stored()
    if not path.exists():
        fail(None, "validation", "No license installed.", command="license remove")
    license_id = None
    try:
        license_id = license_check.read(path.read_text(encoding="utf-8").strip())["id"]
    except license_check.LicenseError:
        pass
    if use_server and license_id:
        _server("license remove", "DELETE", f"/api/licenses/{license_id}", None, True)
    path.unlink()
    if current_output_mode() == "json":
        emit_json(None, "license remove", data={"removed": license_id})
        return
    click.secho("License removed.", fg="green")


def utcnow():
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).replace(tzinfo=None)
