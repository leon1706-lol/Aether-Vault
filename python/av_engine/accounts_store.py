"""The accounts on this computer (`~/.aether-vault/accounts.json`): several at once, each with its own tokens, an
optional 4-digit PIN, and "stay signed in" or "always ask".

Tokens are encrypted with AES-GCM under a random per-account key; that key is wrapped either by a key file on this
computer (stay signed in) or by the PIN together with that file (always ask). A 4-digit PIN stops casual use. It
does not protect against someone who copies these files: there are only 10,000 PINs."""
from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import json
import os
import re
import secrets
import shlex
import subprocess
from urllib.parse import urlsplit
import time
from pathlib import Path

from av_engine import fsutil
from av_engine.exceptions import ReportedValidationError

UNLOCK_SECONDS = 15 * 60
FREE_TRIES, LAST_TRY = 5, 10
_PIN = re.compile(r"^\d{4}$")
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@-]{0,63}$")


class AccountError(ReportedValidationError):
    reason = "account"


class Locked(str):
    """Stands in for a token while the account is locked; a client built with it refuses to talk to the server."""


LOCKED = Locked("av-account-locked")


def _dir() -> Path:
    return fsutil.USER_CONFIG_DIR


def _path() -> Path:
    return _dir() / "accounts.json"


def _private(path: Path) -> None:
    with contextlib.suppress(OSError):
        os.chmod(path, 0o600)


def _write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fsutil.atomic_write_json(path, data)
    _private(path)


def exists() -> bool:
    return _path().exists()


def load() -> dict:
    try:
        data = json.loads(fsutil.read_text_with_retry(_path()))
    except FileNotFoundError:
        return _imported_session({"version": 1, "active": None, "accounts": {}})
    except (OSError, ValueError) as exc:
        raise AccountError(f"{_path()} cannot be read; move it aside to start over ({exc})")
    return data


def _imported_session(data: dict) -> dict:
    """An `av login` session from before accounts existed becomes the first account, once."""
    from av_engine import session_store

    session = session_store.load_session()
    if not session or not session.get("token") or not session.get("url"):
        return data
    name = re.sub(r"[^A-Za-z0-9._@-]", "-", session.get("username") or "sso")[:64] or "sso"
    data["accounts"][name] = _new_entry("server", session["url"], login=session.get("username"))
    _set_tokens(name, data["accounts"][name], {"access": session["token"], "expires_at": session.get("expires_at")})
    data["active"] = name
    _write(_path(), data)
    return data


def save(data: dict) -> None:
    _write(_path(), data)


@contextlib.contextmanager
def _locked_file(seconds: float = 30.0):
    """One writer across processes."""
    _dir().mkdir(parents=True, exist_ok=True)
    with open(_dir() / "accounts.lock", "a+b") as handle:
        deadline = time.monotonic() + seconds
        while not fsutil._try_os_lock(handle):
            if time.monotonic() > deadline:
                raise AccountError("another av process is holding the account file")
            time.sleep(0.05)
        try:
            yield
        finally:
            fsutil._os_unlock(handle)


# ---------------------------------------------------------------------------
# Encryption
# ---------------------------------------------------------------------------

def _device_key() -> bytes:
    path = _dir() / "device.key"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with open(path, "xb") as handle:
                handle.write(secrets.token_bytes(32))
        except FileExistsError:
            pass
        _private(path)
    return path.read_bytes()


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def _seal(key: bytes, plain: bytes, name: str) -> str:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    nonce = secrets.token_bytes(12)
    return _b64(nonce + AESGCM(key).encrypt(nonce, plain, name.encode()))


def _open(key: bytes, sealed: str, name: str) -> bytes:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    raw = base64.b64decode(sealed)
    try:
        return AESGCM(key).decrypt(raw[:12], raw[12:], name.encode())
    except InvalidTag:
        raise AccountError(f"the stored sign-in of '{name}' cannot be decrypted; sign in again")


def _stay_key() -> bytes:
    return hashlib.sha256(b"av-stay-signed-in" + _device_key()).digest()


def _pin_key(pin: str) -> bytes:
    return hashlib.scrypt(pin.encode(), salt=_device_key(), n=2 ** 14, r=8, p=1, dklen=32)


def _new_entry(kind: str, url: str | None = None, login: str | None = None) -> dict:
    return {"kind": kind, "url": url.rstrip("/") if url else None, "login": login, "workspace": None, "pin": None,
            "stay_signed_in": True, "locked": False, "fails": 0, "wait_until": 0, "wrapped": None, "tokens": None}


def _set_tokens(name: str, entry: dict, payload: dict, wrap_key: bytes | None = None) -> None:
    if wrap_key is None:
        wrap_key = secrets.token_bytes(32)
        entry["wrapped"] = _seal(_stay_key(), wrap_key, name)
    entry["tokens"] = _seal(wrap_key, json.dumps(payload).encode(), name)


def _unlock_file(name: str) -> Path:
    return _dir() / f"unlock-{hashlib.sha256(name.encode()).hexdigest()[:16]}.json"


def _unlocked_key(name: str) -> bytes | None:
    path = _unlock_file(name)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if time.time() >= data.get("until", 0):
        path.unlink(missing_ok=True)
        return None
    return base64.b64decode(data["key"])


def is_locked(name: str, entry: dict) -> bool:
    if entry.get("locked"):
        return True
    return bool(entry.get("pin")) and not entry.get("stay_signed_in") and _unlocked_key(name) is None


def _wrap_key(name: str, entry: dict) -> bytes:
    if entry.get("stay_signed_in"):
        return _open(_stay_key(), entry["wrapped"], name)
    key = _unlocked_key(name)
    if key is None:
        raise AccountError(f"'{name}' is locked")
    return key


def tokens_of(name: str, entry: dict) -> dict | None:
    if not entry.get("tokens"):
        return None
    return json.loads(_open(_wrap_key(name, entry), entry["tokens"], name))


# ---------------------------------------------------------------------------
# Accounts
# ---------------------------------------------------------------------------

def get(data: dict, name: str | None) -> tuple[str, dict]:
    name = name or data.get("active")
    if not name or name not in data["accounts"]:
        raise AccountError(f"no account named '{name}': see `av account list`" if name else "no account yet: see `av account add`")
    return name, data["accounts"][name]


def add(name: str, kind: str, url: str | None = None, login: str | None = None, tokens: dict | None = None,
        workspace: str | None = None) -> dict:
    if not _NAME.match(name or ""):
        raise AccountError("an account name has up to 64 letters, digits, dots, dashes, underscores or @")
    with _locked_file():
        data = load()
        entry = data["accounts"].get(name)
        if entry is not None and (entry["kind"] != kind or entry["url"] != (url.rstrip("/") if url else None)):
            raise AccountError(f"an account named '{name}' already exists")
        entry = entry or _new_entry(kind, url, login)
        entry.update(login=login or entry["login"], workspace=workspace, locked=False, fails=0, wait_until=0)
        if tokens is not None:
            if entry.get("pin") and not entry.get("stay_signed_in"):
                entry["pin"], entry["stay_signed_in"] = None, True  # a fresh sign-in replaces a forgotten PIN
            _set_tokens(name, entry, tokens)
        data["accounts"][name] = entry
        data["active"] = name
        save(data)
        return entry


def use(name: str) -> None:
    with _locked_file():
        data = load()
        get(data, name)
        data["active"] = name
        save(data)


def remove(name: str) -> None:
    with _locked_file():
        data = load()
        get(data, name)
        del data["accounts"][name]
        _unlock_file(name).unlink(missing_ok=True)
        if data.get("active") == name:
            data["active"] = next(iter(data["accounts"]), None)
        save(data)


def sign_out(name: str | None = None) -> None:
    """Drops the stored tokens of the named (or active) server account; the account stays listed."""
    with _locked_file():
        data = load()
        entry = data["accounts"].get(name or data.get("active"))
        if entry and entry["kind"] == "server":
            entry["tokens"] = entry["wrapped"] = None
            save(data)


def _check_pin(data: dict, name: str, entry: dict, pin: str) -> None:
    """Counts wrong tries: after five each one costs a wait that doubles, the tenth deletes the stored sign-in."""
    now = time.time()
    if not entry.get("pin"):
        raise AccountError(f"'{name}' has no PIN: set one with `av account pin {name}`")
    if now < entry.get("wait_until", 0):
        raise AccountError(f"too many wrong PINs: wait {int(entry['wait_until'] - now) + 1} seconds")
    salt, expected = base64.b64decode(entry["pin"]["salt"]), base64.b64decode(entry["pin"]["hash"])
    if _PIN.match(pin or "") and hmac.compare_digest(hashlib.scrypt(pin.encode(), salt=salt, n=2 ** 14, r=8, p=1), expected):
        entry["fails"], entry["wait_until"] = 0, 0
        return
    entry["fails"] = entry.get("fails", 0) + 1
    if entry["fails"] >= LAST_TRY:
        entry.update(wrapped=None, tokens=None, pin=None, stay_signed_in=True, locked=False, fails=0, wait_until=0)
        save(data)
        raise AccountError("ten wrong PINs: the stored sign-in was deleted, sign in again")
    if entry["fails"] >= FREE_TRIES:
        entry["wait_until"] = now + 60 * 2 ** (entry["fails"] - FREE_TRIES)
    save(data)
    raise AccountError("wrong PIN")


def set_pin(name: str, pin: str, old: str | None = None, stay_signed_in: bool | None = None) -> None:
    if not _PIN.match(pin or ""):
        raise AccountError("a PIN is exactly four digits")
    with _locked_file():
        data = load()
        name, entry = get(data, name)
        if entry.get("pin"):
            _check_pin(data, name, entry, old or "")
        wrap_key = None
        if entry.get("tokens"):
            wrap_key = (_open(_pin_key(old), entry["wrapped"], name) if entry.get("pin") and not entry["stay_signed_in"]
                        else _open(_stay_key(), entry["wrapped"], name))
        salt = secrets.token_bytes(16)
        entry["pin"] = {"salt": _b64(salt), "hash": _b64(hashlib.scrypt(pin.encode(), salt=salt, n=2 ** 14, r=8, p=1))}
        if stay_signed_in is not None:
            entry["stay_signed_in"] = stay_signed_in
        if wrap_key is not None:
            entry["wrapped"] = _seal(_stay_key() if entry["stay_signed_in"] else _pin_key(pin), wrap_key, name)
        _unlock_file(name).unlink(missing_ok=True)
        save(data)


def set_stay_signed_in(name: str, stay: bool, pin: str) -> None:
    with _locked_file():
        data = load()
        name, entry = get(data, name)
        _check_pin(data, name, entry, pin)
        if entry.get("tokens"):
            current = _stay_key() if entry["stay_signed_in"] else _pin_key(pin)
            wrap_key = _open(current, entry["wrapped"], name)
            entry["wrapped"] = _seal(_stay_key() if stay else _pin_key(pin), wrap_key, name)
        entry["stay_signed_in"] = stay
        _unlock_file(name).unlink(missing_ok=True)
        save(data)


def lock(name: str | None = None) -> str:
    with _locked_file():
        data = load()
        name, entry = get(data, name)
        if not entry.get("pin"):
            raise AccountError(f"'{name}' has no PIN: set one with `av account pin {name}` before locking it")
        entry["locked"] = True
        _unlock_file(name).unlink(missing_ok=True)
        save(data)
        return name


def unlock(name: str | None, pin: str) -> str:
    with _locked_file():
        data = load()
        name, entry = get(data, name)
        _check_pin(data, name, entry, pin)
        entry["locked"] = False
        if not entry.get("stay_signed_in") and entry.get("wrapped"):
            key = _open(_pin_key(pin), entry["wrapped"], name)
            _write(_unlock_file(name), {"key": _b64(key), "until": time.time() + UNLOCK_SECONDS})
        save(data)
        return name


# ---------------------------------------------------------------------------
# What a request is sent with
# ---------------------------------------------------------------------------

def _refresh(url: str, refresh_token: str) -> dict | None:
    import requests

    from av_engine import transport

    transport.check(url)
    resp = requests.post(f"{url}/api/account/refresh", json={"refresh_token": refresh_token}, timeout=10)
    if resp.status_code == 401:
        return None
    resp.raise_for_status()
    body = resp.json()
    return {"access": body["access_token"], "refresh": body["refresh_token"],
            "expires_at": time.time() + body["expires_in"]}


def _stale(payload: dict) -> bool:
    return bool(payload.get("refresh")) and time.time() > (payload.get("expires_at") or 0) - 60


def _current_tokens(name: str) -> dict | None:
    data = load()
    name, entry = get(data, name)
    payload = tokens_of(name, entry)
    if payload is None or not _stale(payload):
        return payload
    # Held across the refresh: a refresh token used twice ends the sign-in on the server.
    with _locked_file():
        data = load()
        name, entry = get(data, name)
        payload = tokens_of(name, entry)
        if payload is None or not _stale(payload):
            return payload
        try:
            fresh = _refresh(entry["url"], payload["refresh"])
        except Exception:
            return payload  # offline: the queue keeps the work, and the next call tries again
        wrap_key = _wrap_key(name, entry)
        if fresh is None:
            entry["tokens"] = entry["wrapped"] = None
        else:
            _set_tokens(name, entry, fresh, wrap_key)
        save(data)
        return fresh


def credential_for(url: str, name: str | None = None) -> str | None:
    """The token of the named (or active) account if it belongs to `url`, LOCKED while it is locked, else None.
    A token is only ever sent to the server it was issued by."""
    data = load()
    name = name or data.get("active")
    entry = data["accounts"].get(name) if name else None
    if entry is None or not entry.get("url") or entry["url"] != url.rstrip("/"):
        return None
    if is_locked(name, entry):
        return LOCKED
    payload = _current_tokens(name)
    return payload["access"] if payload else None


def describe() -> list[dict]:
    data = load()
    return [{"name": name, "kind": e["kind"], "url": e["url"], "login": e["login"], "workspace": e["workspace"],
             "active": name == data.get("active"), "pin": bool(e["pin"]), "stay_signed_in": e["stay_signed_in"],
             "locked": is_locked(name, e), "signed_in": bool(e.get("tokens"))}
            for name, e in sorted(data["accounts"].items())]


# ---------------------------------------------------------------------------
# Connections: named sign-ins to other systems (`av connection`), in the same file and under the same device key
# ---------------------------------------------------------------------------

_KIND = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
REFERENCES = ("env:", "file:", "command:", "login:")


def connections() -> dict[str, dict]:
    """Name -> record. The records hold no readable secret."""
    return dict(load().get("connections") or {})


def connection(name: str) -> dict:
    record = connections().get(name)
    if record is None:
        raise AccountError(f"no connection named '{name}'; `av connection list` shows them")
    return record


def add_connection(name: str, kind: str, url: str = "", *, secret: str = "", reference: str = "",
                   options: dict[str, str] | None = None, allow_private: bool = False, replace: bool = False) -> dict:
    """`secret` is sealed here; `reference` (env:, file:, command:) is stored as written and read at the moment of use."""
    if not _NAME.match(name):
        raise AccountError("a connection name is 1 to 64 letters, digits, '.', '_', '@' or '-'")
    if not _KIND.match(kind):
        raise AccountError("a kind is lowercase letters, digits and '-', such as s3 or mlflow")
    if secret and reference:
        raise AccountError("give a secret or a reference to one, not both")
    if reference and not reference.startswith(REFERENCES):
        raise AccountError(f"a reference starts with {', '.join(REFERENCES)}")
    if reference.startswith("login:"):
        _login_host(name, reference, urlsplit(url).hostname or "")
    record = {"kind": kind, "url": url, "options": dict(options or {}), "allow_private": allow_private,
              "reference": reference, "sealed": _seal(_stay_key(), secret.encode(), name) if secret else ""}
    with _locked_file():
        data = load()
        known = data.setdefault("connections", {})
        if name in known and not replace:
            raise AccountError(f"a connection named '{name}' exists; add --replace to change it")
        known[name] = record
        save(data)
    return record


def remove_connection(name: str) -> None:
    with _locked_file():
        data = load()
        if (data.get("connections") or {}).pop(name, None) is None:
            raise AccountError(f"no connection named '{name}'")
        save(data)


def _login_host(name: str, reference: str, host: str) -> None:
    from av_engine import logins

    try:
        if not logins.allowed(reference, host):
            raise AccountError(f"connection '{name}': this sign-in is only used for its own tool's address, not {host or 'this one'}")
    except logins.LoginError as exc:
        raise AccountError(f"connection '{name}': {exc}") from exc


def connection_secret(name: str, environ: dict[str, str] | None = None, *, host: str = "") -> str:
    """The secret, or "" when the connection has none. Never log what this returns. `host` is where it will be sent:
    another tool's sign-in is refused for any address but that tool's own."""
    record = connection(name)
    if record.get("sealed"):
        return _open(_stay_key(), record["sealed"], name).decode()
    reference = record.get("reference") or ""
    if not reference:
        return ""
    scheme, _, rest = reference.partition(":")
    if scheme == "login":
        from av_engine import logins

        _login_host(name, reference, host or urlsplit(record.get("url") or "").hostname or "")
        try:
            return logins.read(reference)
        except logins.LoginError as exc:
            raise AccountError(f"connection '{name}': {exc}") from exc
    if scheme == "env":
        value = (os.environ if environ is None else environ).get(rest)
        if value is None:
            raise AccountError(f"connection '{name}': the environment variable {rest} is not set")
        return value
    if scheme == "file":
        try:
            return Path(rest).expanduser().read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError) as exc:
            raise AccountError(f"connection '{name}': cannot read {rest} ({exc})") from exc
    # no shell: the text is one program and its arguments
    command = rest if os.name == "nt" else shlex.split(rest)
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=30, check=False)
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        raise AccountError(f"connection '{name}': the secret command did not run ({type(exc).__name__})") from exc
    if done.returncode != 0:
        raise AccountError(f"connection '{name}': the secret command ended with status {done.returncode}")
    return done.stdout.strip()
