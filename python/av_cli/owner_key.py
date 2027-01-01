"""The admin key on the owner's side: making it, saving it to the Desktop, and handing only its hash to the server."""
from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
from pathlib import Path

from av_engine.exceptions import ReportedValidationError
from av_engine.fsutil import module_command

FILE_NAME = "Aether-Vault-Admin-Key.txt"
_ALPHABET = "abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no look-alikes
MIN_LENGTH = 8


class OwnerKeyError(ReportedValidationError):
    reason = "owner_key"


def random_key() -> str:
    return "".join(secrets.choice(_ALPHABET) for _ in range(24))


def is_weak(key: str) -> bool:
    return len(key) < 12 or key.isdigit() or len(set(key)) < 6


def desktop_dir() -> Path:
    """The real Desktop: OneDrive moves it, so Windows is asked for the known folder."""
    if sys.platform == "win32":  # pragma: no cover - the Windows branch; other platforms take the line below
        import ctypes
        import uuid

        folder = (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID("B4BFCC3A-DB2C-424C-B029-7FE99A87C641").bytes_le)
        found = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(folder), 0, None, ctypes.byref(found)) == 0:
            path = found.value
            ctypes.windll.ole32.CoTaskMemFree(found)
            return Path(path)
    return Path.home() / "Desktop"


def default_path() -> Path:
    return desktop_dir() / FILE_NAME


def _only_for_me(path: Path) -> None:
    if sys.platform == "win32":  # pragma: no cover - needs Windows
        user = os.environ.get("USERNAME")
        if user:
            subprocess.run(["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:F"], capture_output=True,
                           check=False)
        return
    os.chmod(path, 0o600)


def save(path: Path, email: str, key: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")
    _only_for_me(path)  # before the key is in it
    path.write_bytes(f"Aether-Vault admin key\nEmail: {email}\nKey: {key}\n\n"
                     "Move this into a password manager and delete this file.\n".encode())
    return path


def read(path: Path) -> str | None:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    return next((line.removeprefix("Key:").strip() for line in lines if line.startswith("Key:")), None)


def install_on_server(email: str, key: str, container: str | None, device: dict) -> None:
    """Runs the server's owner tool with the request on standard input; `container` None runs it with this Python."""
    from av_server.passwords import hash_password

    command = ([*module_command("av_server.owner_tool"), "set"] if container is None
               else ["docker", "exec", "-i", container, "python", "-m", "av_server.owner_tool", "set"])
    request = json.dumps({"email": email, "key_hash": hash_password(key), **device})
    try:
        done = subprocess.run(command, input=request, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise OwnerKeyError(f"could not run the owner tool on the server: {exc}")
    lines = done.stdout.strip().splitlines()
    try:
        answer = json.loads(lines[-1]) if lines else {}
    except ValueError:
        answer = {}
    if done.returncode != 0 or not answer.get("ok"):
        raise OwnerKeyError(f"the server refused: {answer.get('error') or done.stderr.strip()[-300:] or done.returncode}")
