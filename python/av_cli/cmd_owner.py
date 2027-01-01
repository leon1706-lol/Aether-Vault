"""av owner — the admin key, staff roles and license signing: what only the owner of Aether-Vault does."""
import json
import contextlib
import os
import secrets
import sys
import time
from datetime import timedelta
from pathlib import Path

from .core import *  # noqa: F401,F403
from .core import current_output_mode, emit_json, fail
from av_engine import fsutil
from av_engine import accounts_store
from . import account_api, owner_key
from .cmd_license import utcnow
from .device import device_hashes

_PLANS = ("pro", "team", "enterprise", "enterprise_plus")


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


def _done(command: str, data: dict, text: str) -> None:
    if current_output_mode() == "json":
        emit_json(None, command, data=data)
    else:
        click.secho(text, fg="green")


def _signing_key(command: str):
    """(key id, private key): the newest key file whose public half the package knows."""
    from av_server import license_check
    from cryptography.hazmat.primitives import serialization

    known = license_check.public_keys()
    for path in sorted(owner_dir().glob("license-*.key"), key=lambda p: p.stat().st_mtime, reverse=True):
        key_id = path.stem.removeprefix("license-")
        if key_id in known:
            return key_id, serialization.load_pem_private_key(path.read_bytes(), password=None)
    fail(None, "validation", "No license signing key: run `av owner license-keygen` once.", command=command)


@click.group(name="owner")
def owner() -> None:
    """The owner's tools."""


@owner.command(name="license-keygen")
def license_keygen() -> None:
    """Make a signing key. The private half stays in your home folder; the public half ships with the package."""
    from av_server import license_check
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
    _done("owner license-keygen", {"key_id": key_id, "private_key": str(path)},
          f"Signing key {key_id} created.\nBack up {path} now: without it no new license can be made.\n"
          f"Commit {license_check.KEYS_PATH.name} so that others accept the keys you sign.")


@owner.group(name="license")
def license_() -> None:
    """Issue, list and revoke license keys."""


@license_.command(name="issue")
@click.option("--firm", required=True, help="Who the license is for.")
@click.option("--plan", type=click.Choice(_PLANS), default="team")
@click.option("--users", type=click.IntRange(min=1), default=5)
@click.option("--days", type=click.IntRange(min=1, max=365), default=365)
@click.option("--device", default=None, metavar="HASH", help="Bind to one computer (`av device id`).")
@click.option("--trial", is_flag=True, help="A 14-day key for one computer.")
def issue(firm: str, plan: str, users: int, days: int, device: str | None, trial: bool) -> None:
    """Sign a new license key."""
    from av_server import license_check, pricing

    if trial:
        if not device:
            fail(None, "validation", "--trial needs --device HASH (`av device id`).", command="owner license issue")
        days = pricing.load_catalog()["trial"]["days"]
    key_id, private = _signing_key("owner license issue")
    start = utcnow() - timedelta(minutes=5)
    payload = license_check.build_payload(
        key_id=key_id, license_id=f"lic-{secrets.token_hex(8)}", firm=firm, plan=plan, users=users,
        features=pricing.features_of(plan), start=start, end=start + timedelta(days=days), device=device)
    key = license_check.sign(payload, private)
    data = ledger()
    data[payload["id"]] = {"firm": firm, "plan": plan, "users": users, "ends": payload["end"], "trial": trial,
                           "revoked": False}
    _save_ledger(data)
    _done("owner license issue", {"license_id": payload["id"], "key": key, "ends": payload["end"]},
          f"{payload['id']} until {payload['end'][:10]}:\n{key}")


@license_.command(name="list")
def list_cmd() -> None:
    """Every license issued from this computer."""
    rows = [{"license_id": key, **value} for key, value in sorted(ledger().items(), key=lambda kv: kv[1]["ends"])]
    if current_output_mode() == "json":
        emit_json(None, "owner license list", data={"licenses": rows})
        return
    for row in rows:
        click.echo(f"{row['license_id']}  {row['firm']}  {row['plan']}  until {row['ends'][:10]}"
                   + ("  REVOKED" if row["revoked"] else ""))
    if not rows:
        click.echo("No licenses issued yet.")


@license_.command(name="revoke")
@click.argument("license_id")
def revoke(license_id: str) -> None:
    """Mark a key revoked, here and on the server you are signed in to as an admin."""
    data = ledger()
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
        fail(None, "validation", "No such license here; sign in to the server to revoke it there.",
             command="owner license revoke")
    _done("owner license revoke", {"license_id": license_id, "server": server is not None},
          f"Revoked {license_id}" + (" on the server too." if server else " in your list only."))


# ---------------------------------------------------------------------------
# The admin key
# ---------------------------------------------------------------------------

_CONTAINER = "aether-vault-engine"


def _new_key(own: bool, command: str) -> str:
    """A random key, or the owner's own (AV_OWNER_NEW_KEY or a hidden prompt)."""
    if not own:
        return owner_key.random_key()
    key = os.environ.get("AV_OWNER_NEW_KEY")
    if not key:
        if current_output_mode() == "json" or not sys.stdin.isatty():
            fail(None, "validation", "Set AV_OWNER_NEW_KEY to pass your own key.", command=command)
        key = click.prompt("Your key", hide_input=True, confirmation_prompt=True)
    if len(key) < owner_key.MIN_LENGTH:
        fail(None, "validation", f"A key has at least {owner_key.MIN_LENGTH} characters.", command=command)
    if owner_key.is_weak(key) and current_output_mode() != "json":
        click.secho("Warning: this key is easy to guess.", fg="yellow", err=True)
    return key


def _url(url: str | None) -> str:
    if url:
        return url.rstrip("/")
    stored = accounts_store.load()
    active = stored["accounts"].get(stored.get("active") or "")
    return active["url"] if active and active.get("url") else "http://localhost:8000"


def _post(url: str, path: str, body: dict, command: str) -> tuple[int, dict]:
    import requests

    try:
        resp = requests.post(f"{url}{path}", json=body, timeout=30)
        answer = resp.json()
    except Exception:
        fail(None, "unreachable_queued", f"Could not reach {url} — nothing changed.", command=command)
    if resp.status_code == 404:
        fail(None, "validation", "The server has no accounts switched on: set AV_ACCOUNTS=1 there.", command=command)
    return resp.status_code, answer


def _error_of(body: dict) -> str:
    detail = body.get("detail") if isinstance(body, dict) else None
    return detail.get("error", "refused") if isinstance(detail, dict) else str(detail or "refused")


def _ask(env: str, prompt: str) -> str:
    value = os.environ.get(env)
    if value:
        return value
    if current_output_mode() == "json" or not sys.stdin.isatty():
        return ""
    return click.prompt(prompt, hide_input=True)


key_file_option = click.option("--key-file", type=click.Path(dir_okay=False, path_type=Path), default=None,
                               help="Default: Aether-Vault-Admin-Key.txt on the Desktop.")


@owner.command(name="init")
@click.option("--email", required=True, help="The owner's address.")
@click.option("--own-key", is_flag=True, help="Choose the key yourself (at least 8 characters).")
@click.option("--container", default=_CONTAINER, help="The running engine container.")
@click.option("--direct", is_flag=True, help="The server runs without Docker on this computer.")
@key_file_option
def init(email: str, own_key: bool, container: str, direct: bool, key_file: Path | None) -> None:
    """Make yourself the admin. The key is written to the Desktop and never shown."""
    email = email.strip().lower()
    key = _new_key(own_key, "owner init")
    owner_key.install_on_server(email, key, None if direct else container, device_hashes())
    path = owner_key.save(key_file or owner_key.default_path(), email, key)
    _done("owner init", {"key_file": str(path)},
          f"You are the admin. The key is in {path}\nMove it into a password manager and delete the file.")


@owner.command(name="login")
@click.option("--email", required=True)
@click.option("--url", default=None, help="The server (default: the active account's).")
@key_file_option
def login(email: str, url: str | None, key_file: Path | None) -> None:
    """Sign in with the admin key (AV_OWNER_KEY, the key file or a prompt)."""
    url, email = _url(url), email.strip().lower()
    key = os.environ.get("AV_OWNER_KEY") or owner_key.read(key_file or owner_key.default_path()) \
        or _ask("AV_OWNER_KEY", "Admin key")
    if not key:
        fail(None, "validation", "No key: set AV_OWNER_KEY or give --key-file.", command="owner login")
    body = {"email": email, "key": key, **{k: v for k, v in device_hashes().items() if v}}
    if os.environ.get("AV_TOTP"):
        body["totp"] = os.environ["AV_TOTP"]
    if os.environ.get("AV_OWNER_CODE"):
        body["code"] = os.environ["AV_OWNER_CODE"]
    status, answer = _post(url, "/api/account/owner-login", body, "owner login")
    if status == 401 and _error_of(answer) == "device_code_required":
        code = _ask("AV_OWNER_CODE", "This computer is new. Code from your mail")
        if not code:
            fail(None, "login_required", "A code was mailed to you: repeat with AV_OWNER_CODE set.",
                 command="owner login", data={"reason": "device_code_required"})
        status, answer = _post(url, "/api/account/owner-login", {**body, "code": code}, "owner login")
    if status != 200:
        fail(None, "auth_failed", _error_of(answer).replace("_", " "), command="owner login",
             data={"reason": _error_of(answer)})
    name, _ = account_api.store_sign_in(url, answer)
    _done("owner login", {"account": name, "url": url,
                          "two_step_setup_required": answer.get("two_step_setup_required", False)},
          f"Signed in as admin on {url}."
          + ("\nSet up two-step codes on your account page." if answer.get("two_step_setup_required") else ""))


@owner.command(name="reset-key")
@click.option("--email", required=True)
@click.option("--url", default=None)
@click.option("--own-key", is_flag=True)
@click.option("--local", "local_only", is_flag=True, help="On the server itself, without email.")
@click.option("--wait-approval", is_flag=True, help="Wait for the button in the mail instead of typing the code.")
@click.option("--container", default=_CONTAINER)
@click.option("--direct", is_flag=True)
@key_file_option
def reset_key(email, url, own_key, local_only, wait_approval, container, direct, key_file) -> None:
    """Replace the admin key. The old key and every admin sign-in stop working."""
    email = email.strip().lower()
    command = "owner reset-key"
    key = _new_key(own_key, command)
    if local_only:
        owner_key.install_on_server(email, key, None if direct else container, device_hashes())
    else:
        url = _url(url)
        status, answer = _post(url, "/api/account/owner-reset/request", {"email": email}, command)
        if status != 200:
            fail(None, "validation", _error_of(answer).replace("_", " "), command=command,
                 data={"reason": _error_of(answer)})
        body = {"reset_id": answer["reset_id"], "new_key": key}
        if not wait_approval:
            body["code"] = _ask("AV_OWNER_CODE", "Code from your mail")
        deadline = time.time() + (600 if wait_approval else 0)
        while True:
            status, answer = _post(url, "/api/account/owner-reset/finish", body, command)
            if status == 200 or _error_of(answer) != "approval_required" or time.time() >= deadline:
                break
            time.sleep(5)
        if status != 200:
            fail(None, "auth_failed", _error_of(answer).replace("_", " "), command=command,
                 data={"reason": _error_of(answer)})
    path = owner_key.save(key_file or owner_key.default_path(), email, key)
    _done(command, {"key_file": str(path)}, f"New admin key written to {path}")


def _admin_call(command: str, method: str, path: str, body: dict | None = None):
    _, entry, token = account_api.account_token(None, command)
    return account_api.call(entry["url"], method, path, token=token, json_body=body, command=command)


@owner.command(name="grant")
@click.argument("email")
@click.option("--role", type=click.Choice(["admin", "developer"]), required=True)
def grant(email: str, role: str) -> None:
    """Make another verified account an admin or developer."""
    data = _admin_call("owner grant", "POST", "/api/platform/staff", {"email": email, "role": role})
    _done("owner grant", data, f"Granted {role}.")


@owner.command(name="revoke")
@click.argument("email")
def revoke_role(email: str) -> None:
    """Take an account's platform role away."""
    data = _admin_call("owner revoke", "POST", "/api/platform/staff/revoke", {"email": email})
    _done("owner revoke", data, "Role removed.")


def _legal_gaps() -> list[str]:
    """The marked gaps of the legal pages, when this runs inside a source checkout."""
    from . import docs_sync

    try:
        root = docs_sync.find_root()
    except docs_sync.NotACheckout:
        return []
    return sorted(docs_sync._script(root, "build_site").legal_gaps(root))


@owner.command(name="launch-check")
@click.option("--legal-reviewed", is_flag=True, help="Terms, privacy, imprint and license texts were checked.")
@click.option("--vat-reviewed", is_flag=True, help="You know how VAT is reported.")
@click.option("--license-key-backed-up", is_flag=True, help="The private license signing key is backed up.")
def launch_check(legal_reviewed: bool, vat_reviewed: bool, license_key_backed_up: bool) -> None:
    """Check everything that must be true before real money changes hands."""
    body = {"confirmed": {"legal": legal_reviewed, "vat": vat_reviewed, "license_key_backup": license_key_backed_up},
            "legal_gaps": _legal_gaps()}
    data = _admin_call("owner launch-check", "POST", "/api/platform/launch-check", body)
    if current_output_mode() == "json":
        if not data["passed"]:
            fail(None, "validation", "the launch check did not pass", command="owner launch-check", data=data)
        emit_json(None, "owner launch-check", data=data)
        return
    for check in data["checks"]:
        click.secho(f"{'ok ' if check['ok'] else 'NO '} {check['id']:<14} {check['detail']}",
                    fg="green" if check["ok"] else "red")
    if not data["passed"]:
        fail(None, "validation", "the launch check did not pass", command="owner launch-check", quiet_text=True)
    click.secho("All checks passed. AV_BILLING_MODE=live may now be set.", fg="green")


@owner.command(name="list")
def staff() -> None:
    """Every admin and developer."""
    rows = _admin_call("owner list", "GET", "/api/platform/staff")
    if current_output_mode() == "json":
        emit_json(None, "owner list", data={"staff": rows})
        return
    for row in rows:
        click.echo(f"{row['role']:<10} {row['email']}" + ("" if row["two_step"] else "  (no two-step codes)"))
