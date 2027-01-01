"""What `av replay-actions --execute` may run: only commands from an action log signed by a trusted key,
as a structured argv (never a shell string or a shell wrapper), and never on the `local` driver."""
from __future__ import annotations

import os
import re
from pathlib import Path

_SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "fish", "csh", "tcsh", "cmd", "powershell", "pwsh", "wsl"}
_INTERPRETERS = {"python", "python3", "py", "node", "perl", "ruby", "php", "lua", "deno", "bun"}
_EVAL_FLAGS = {"-c", "/c", "/k", "-command", "-encodedcommand", "-e", "-r", "-s", "--eval", "--command", "-ec"}
_HEX_KEY = re.compile(r"^[0-9a-f]{64}$")


def trusted_keys(repo_root: Path) -> set[str]:
    """Public keys (hex) whose signed logs may be replayed: this repo's own key, `.av/trusted_keys` (one per line)
    and `AV_TRUSTED_KEYS` (comma separated)."""
    from av_core import signing

    keys: set[str] = set()
    own = signing.load_public_key_hex(repo_root)
    if own:
        keys.add(own.lower())
    listed = Path(repo_root) / ".av" / "trusted_keys"
    candidates = listed.read_text(encoding="utf-8").splitlines() if listed.exists() else []
    candidates += os.environ.get("AV_TRUSTED_KEYS", "").split(",")
    for raw in candidates:
        value = raw.split("#", 1)[0].strip().lower()
        if _HEX_KEY.match(value):
            keys.add(value)
    return keys


def log_signer_problem(doc: dict | None, repo_root: Path) -> str | None:
    """Why the action log may not be trusted, or None when it is signed by a trusted key."""
    from av_engine import casobj

    if not doc:
        return "the action log could not be read"
    ok, reason = casobj.verify_object(doc)
    if not ok:
        return f"the action log is not validly signed ({reason})"
    if str(doc["signature"].get("public_key", "")).lower() not in trusted_keys(repo_root):
        return "the action log is signed by a key that is not trusted (add it to .av/trusted_keys)"
    return None


def command_problem(command: object) -> str | None:
    """Why a logged command may not be re-run, or None. Only a non-empty argv list of strings is accepted."""
    if not isinstance(command, list) or not command or not all(isinstance(a, str) and a for a in command):
        return "the command is not a structured argv list"
    if any("\x00" in a for a in command):
        return "the command contains a NUL byte"
    name = re.split(r"[\\/]", command[0])[-1].lower()
    name = re.sub(r"\.(exe|cmd|bat|com)$", "", name)
    if name in _SHELLS:
        return f"shell wrapper {name!r} is not allowed"
    if name in _INTERPRETERS or re.match(r"^python[0-9.]*$", name):
        if any(a.lower() in _EVAL_FLAGS for a in command[1:]):
            return f"inline code through {name!r} is not allowed"
    if name in ("env", "sudo", "doas", "xargs", "nohup", "time", "timeout") and len(command) > 1:
        return f"{name!r} can launch an arbitrary program and is not allowed"
    return None
