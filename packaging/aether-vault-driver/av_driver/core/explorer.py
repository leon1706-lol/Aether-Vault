"""Entries in the file manager's menu, opt-in and per user, without administrator rights: Windows Explorer (under "Show more
options" on Windows 11), GNOME Files scripts on Linux, a Finder service on macOS (preview, not tested on a Mac).

Every entry runs `av driver explorer run ACTION PATH` and passes the path as one argument, never through a shell."""
from __future__ import annotations

import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from av_driver.core.files import atomic_write_json, driver_home, read_versioned

ACTIONS = {"mount": "Mount this version", "differences": "Show differences", "origin": "Where did this come from?",
           "unmount": "Unmount this version"}
PREFIX = "AetherVault."
CLASSES = r"Software\Classes"
OF_A_FILE = "origin"  # the one entry offered on files; the others are for folders


def targets(action: str) -> str:
    return r"*\shell" if action == OF_A_FILE else r"Directory\shell"


def file_name(action: str) -> str:
    """The menu title as a file name: Windows allows no question mark."""
    return ACTIONS[action].rstrip("?")


def command(action: str) -> list[str]:
    return [str(Path(sys.executable)), "-m", "av_cli.main", "driver", "explorer", "run", action]


def _wanted_path() -> Path:
    return driver_home() / "explorer.json"


def wanted() -> bool:
    """Whether the user asked for the entries; `off` takes them away and `on` puts them back."""
    return bool(read_versioned(_wanted_path(), 1, {"version": 1, "on": False}).get("on"))


def windows_command(action: str) -> str:
    """The command line Explorer runs. It starts the program directly (no shell); "%1" stays one argument, spaces and `&` included."""
    return subprocess.list2cmdline(command(action)) + ' "%1"'


def nautilus_dir() -> Path:
    return Path.home() / ".local" / "share" / "nautilus" / "scripts" / "Aether-Vault"


def services_dir() -> Path:
    return Path.home() / "Library" / "Services"


def script(action: str) -> str:
    """A GNOME Files script: the first selected path arrives in a variable, one per line."""
    run = " ".join(shlex.quote(part) for part in command(action))
    return ('#!/bin/sh\ntarget=$(printf %s "$NAUTILUS_SCRIPT_SELECTED_FILE_PATHS" | head -n 1)\n'
            f'[ -n "$target" ] || target=$PWD\nexec x-terminal-emulator -e {run} "$target"\n')


def workflow(action: str) -> tuple[str, str]:
    """(Info.plist, document.wflow) of a Finder service that hands the selected folder to the command as one argument."""
    title = ACTIONS[action]
    offered = "public.item" if action == OF_A_FILE else "public.folder"
    run = " ".join(shlex.quote(part) for part in command(action))
    info = ('<?xml version="1.0" encoding="UTF-8"?>\n<plist version="1.0"><dict><key>NSServices</key><array><dict>'
            f"<key>NSMenuItem</key><dict><key>default</key><string>{title}</string></dict>"
            "<key>NSMessage</key><string>runWorkflowAsService</string>"
            f"<key>NSSendFileTypes</key><array><string>{offered}</string></array></dict></array></dict></plist>\n")
    script_text = f'for f in "$@"; do {run} "$f"; done'.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    document = ('<?xml version="1.0" encoding="UTF-8"?>\n<plist version="1.0"><dict><key>actions</key><array><dict><key>action</key><dict>'
                "<key>BundleIdentifier</key><string>com.apple.RunShellScript</string><key>ActionParameters</key><dict>"
                f"<key>COMMAND_STRING</key><string>{script_text}</string><key>inputMethod</key><integer>1</integer>"
                "<key>shell</key><string>/bin/sh</string></dict></dict></dict></array><key>workflowMetaData</key><dict>"
                "<key>workflowTypeIdentifier</key><string>com.apple.Automator.servicesMenu</string></dict></dict></plist>\n")
    return info, document


def install() -> list[str]:
    """Creates the entries and remembers that they are wanted. Returns where they are."""
    atomic_write_json(_wanted_path(), {"version": 1, "on": True})
    return _create()


def _create() -> list[str]:
    made: list[str] = []
    if sys.platform == "win32":  # pragma: no cover - the combined run is on Linux; the Driver tests cover it on Windows
        import winreg

        for action, title in ACTIONS.items():
            key_path = f"{CLASSES}\\{targets(action)}\\{PREFIX}{action}"
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path) as key:
                winreg.SetValueEx(key, None, 0, winreg.REG_SZ, f"Aether-Vault: {title}")
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path + r"\command") as key:
                winreg.SetValueEx(key, None, 0, winreg.REG_SZ, windows_command(action))
            made.append(f"HKCU\\{key_path}")
    elif sys.platform == "darwin":
        for action in ACTIONS:
            contents = services_dir() / f"Aether-Vault {file_name(action)}.workflow" / "Contents"
            contents.mkdir(parents=True, exist_ok=True)
            info, document = workflow(action)
            (contents / "Info.plist").write_text(info, encoding="utf-8")
            (contents / "document.wflow").write_text(document, encoding="utf-8")
            made.append(str(contents.parent))
    else:
        nautilus_dir().mkdir(parents=True, exist_ok=True)
        for action in ACTIONS:
            path = nautilus_dir() / file_name(action)
            path.write_text(script(action), encoding="utf-8", newline="\n")
            path.chmod(0o755)
            made.append(str(path))
    return made


def remove(forget: bool = True) -> int:
    """Takes the entries away; with `forget` False they come back at the next `av driver on`. Returns how many there were."""
    if forget:
        _wanted_path().unlink(missing_ok=True)
    count = 0
    if sys.platform == "win32":  # pragma: no cover - the combined run is on Linux; the Driver tests cover it on Windows
        import winreg

        for action in ACTIONS:
            key_path = f"{CLASSES}\\{targets(action)}\\{PREFIX}{action}"
            for sub in (key_path + r"\command", key_path):
                try:
                    winreg.DeleteKey(winreg.HKEY_CURRENT_USER, sub)
                    count += sub == key_path
                except FileNotFoundError:
                    pass
    elif sys.platform == "darwin":
        for action in ACTIONS:
            bundle = services_dir() / f"Aether-Vault {file_name(action)}.workflow"
            if bundle.is_dir():
                shutil.rmtree(bundle)
                count += 1
    else:
        count = len(list(nautilus_dir().glob("*"))) if nautilus_dir().is_dir() else 0
        shutil.rmtree(nautilus_dir(), ignore_errors=True)
    return count


def restore() -> None:
    if wanted():
        _create()
