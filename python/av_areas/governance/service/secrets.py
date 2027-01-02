"""The deployment's `.env` encrypted at rest. The key comes from the environment, never from a command line."""
from __future__ import annotations

import base64
import hashlib
import os
import re
import stat
from pathlib import Path

from av_core.errors import AVError

from .. import contracts

HEADER = "AV-SEALED-1"
ENV_KEY = "AV_SECRETS_KEY"
SENSITIVE = re.compile(r"^[ \t]*(?:export[ \t]+)?([A-Za-z0-9_]*(?:TOKEN|SECRET|PASSWORD|KEY|USERS)[A-Za-z0-9_]*)[ \t]*=[ \t]*\S", re.M)


def sensitive_keys(env_text: str) -> list[str]:
    """Names of the variables in a dotenv text that carry a non-empty secret-looking value."""
    return sorted(set(SENSITIVE.findall(env_text)))


def _fernet():
    try:
        from cryptography.fernet import Fernet
    except ImportError as exc:  # pragma: no cover - cryptography ships in every supported install
        raise AVError("validation", "cryptography is not installed -- pip install 'aether-vault[sign]'.") from exc
    raw = os.environ.get(ENV_KEY, "")
    if not raw:
        raise AVError("validation", f"set ${ENV_KEY} (a long random string) first; it is never read from the command line.")
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(raw.encode()).digest()))


def seal(request: contracts.SealEnv, context) -> dict:
    source = Path(request.env_file)
    if not source.is_file():
        raise AVError("validation", f"{request.env_file} does not exist.")
    cipher = _fernet()
    raw = source.read_bytes()
    token = cipher.encrypt(raw).decode()
    target = Path(request.out_path)
    target.write_bytes(f"{HEADER}\n{token}\n".encode())
    os.chmod(target, stat.S_IRUSR | stat.S_IWUSR)
    if request.remove_plain:
        source.unlink()
    return {"sealed": str(target), "plain_removed": request.remove_plain,
            "secrets": len(sensitive_keys(raw.decode("utf-8", "replace")))}


def unseal(request: contracts.UnsealEnv, context) -> dict:
    """Writes the plaintext to `out_path` (owner only), or returns it as `plain` for a start-up pipe."""
    source = Path(request.in_path)
    if not source.is_file():
        raise AVError("validation", f"{request.in_path} does not exist.")
    lines = source.read_text(encoding="utf-8").splitlines()
    if len(lines) != 2 or lines[0] != HEADER:
        raise AVError("validation", f"{request.in_path} is not a sealed env file.")
    cipher = _fernet()
    from cryptography.fernet import InvalidToken

    try:
        plain = cipher.decrypt(lines[1].encode())
    except InvalidToken as exc:
        raise AVError("validation", "wrong key, or the sealed file was altered.") from exc
    if request.to_stdout:
        return {"plain": plain}
    if not request.out_path:
        raise AVError("validation", "pass --out PATH or --stdout.")
    Path(request.out_path).write_bytes(plain)
    os.chmod(request.out_path, stat.S_IRUSR | stat.S_IWUSR)
    return {"written": request.out_path}


def state(request: contracts.SecretsState, context) -> dict:
    plain = Path(request.env_file)
    exposed = sensitive_keys(plain.read_text(encoding="utf-8", errors="replace")) if plain.is_file() else []
    return {"plaintext_file": str(plain) if exposed else None, "exposed_variables": exposed,
            "sealed_file": str(request.sealed_path) if Path(request.sealed_path).is_file() else None}
