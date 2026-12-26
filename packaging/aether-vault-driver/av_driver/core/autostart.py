"""Start at login, opt-in: a systemd user unit, a launchd agent, or a per-user Windows Run entry. No administrator rights,
and `remove` leaves nothing behind."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

NAME = "aether-vault-driver"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
LABEL = "dev.aether-vault.driver"


def command() -> list[str]:
    """What the login entry runs: the runtime, with this Python. On Windows the windowless interpreter, so nothing flashes."""
    exe = Path(sys.executable)
    if sys.platform == "win32" and exe.with_name("pythonw.exe").is_file():
        exe = exe.with_name("pythonw.exe")
    return [str(exe), "-m", "av_driver.core.runtime"]


def unit_path() -> Path:
    return Path.home() / ".config" / "systemd" / "user" / f"{NAME}.service"


def agent_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def _systemd_text() -> str:
    return ("[Unit]\nDescription=AV Driver runtime\n\n[Service]\nType=simple\nExecStart="
            + " ".join(f'"{part}"' for part in command()) + "\nRestart=no\n\n[Install]\nWantedBy=default.target\n")


def _launchd_text() -> str:
    args = "".join(f"<string>{part}</string>" for part in command())
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<plist version="1.0"><dict>'
            f"<key>Label</key><string>{LABEL}</string><key>ProgramArguments</key><array>{args}</array>"
            "<key>RunAtLoad</key><true/></dict></plist>\n")


def _systemctl(*args: str) -> None:
    try:
        subprocess.run(["systemctl", "--user", *args], check=False, capture_output=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        pass


def enable() -> str:
    """Create the login entry; returns where it is."""
    if sys.platform == "win32":  # pragma: no cover - the Windows registry branch is covered by tests/driver/windows on Windows
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, NAME, 0, winreg.REG_SZ, subprocess.list2cmdline(command()))
        return f"HKCU\\{RUN_KEY}\\{NAME}"
    if sys.platform == "darwin":
        path = agent_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_launchd_text(), encoding="utf-8")
        return str(path)
    path = unit_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_systemd_text(), encoding="utf-8")
    _systemctl("daemon-reload")
    _systemctl("enable", f"{NAME}.service")
    return str(path)


def remove() -> bool:
    """Remove the login entry. True when there was one."""
    if sys.platform == "win32":  # pragma: no cover - see enable()
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, NAME)
        except FileNotFoundError:
            return False
        return True
    path = agent_path() if sys.platform == "darwin" else unit_path()
    if not path.is_file():
        return False
    if sys.platform != "darwin":
        _systemctl("disable", f"{NAME}.service")
    path.unlink()
    if sys.platform != "darwin":
        _systemctl("daemon-reload")
    return True


def is_enabled() -> bool:
    if sys.platform == "win32":  # pragma: no cover - see enable()
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
                winreg.QueryValueEx(key, NAME)
        except FileNotFoundError:
            return False
        return True
    return (agent_path() if sys.platform == "darwin" else unit_path()).is_file()
