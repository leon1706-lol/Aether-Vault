"""This computer's identity, as two keyed hashes. The raw machine id and MAC address never leave the computer."""
from __future__ import annotations

import hashlib
import hmac
import subprocess
import sys
import uuid
from pathlib import Path

_KEY = b"aether-vault/device/v1"


def _hashed(value: str | None) -> str | None:
    return hmac.new(_KEY, value.strip().lower().encode(), hashlib.sha256).hexdigest() if value and value.strip() else None


def _windows_machine_id() -> str | None:
    import winreg

    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0,
                        winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
        return winreg.QueryValueEx(key, "MachineGuid")[0]


def _mac_machine_id() -> str | None:
    out = subprocess.run(["ioreg", "-rd1", "-c", "IOPlatformExpertDevice"], capture_output=True, text=True,
                         timeout=10).stdout
    for line in out.splitlines():
        if "IOPlatformUUID" in line:
            return line.split('"')[-2]
    return None


def _linux_machine_id(paths=("/etc/machine-id", "/var/lib/dbus/machine-id")) -> str | None:
    for path in paths:
        try:
            value = Path(path).read_text(encoding="ascii").strip()
        except OSError:
            continue
        if value:
            return value
    return None


def machine_id() -> str | None:
    try:
        if sys.platform == "win32":
            return _windows_machine_id()
        if sys.platform == "darwin":
            return _mac_machine_id()
        return _linux_machine_id()
    except (OSError, subprocess.SubprocessError):
        return None


def mac_address() -> str | None:
    node = uuid.getnode()
    # A set multicast bit means Python made the number up because it found no real address.
    if (node >> 40) & 1:
        return None
    return f"{node:012x}"


def device_hashes() -> dict:
    return {"machine_hash": _hashed(machine_id()), "mac_hash": _hashed(mac_address())}
