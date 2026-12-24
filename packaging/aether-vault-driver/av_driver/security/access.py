"""Agents and what they may do with mounts. An agent is a program that sends a token (`AV_AGENT_TOKEN`). The limit, stated
plainly: a program of the same user can leave the token out, and it can always open a mounted folder. The rules control
mounting, overlays, commits and reads through the Driver; a hard wall between agents needs containers."""
from __future__ import annotations

import fnmatch
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from av_driver.core.files import atomic_write_json, driver_home
from av_driver.errors import DriverError
from av_driver.rules import agents

TOKEN_ENV = "AV_AGENT_TOKEN"
PREFIX = "avd_agent_"
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


def path() -> Path:
    return driver_home() / "agents.json"


def audit_path() -> Path:
    return driver_home() / "logs" / "access.jsonl"


def _load() -> dict[str, Any]:
    try:
        stored = json.loads(path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"version": 1, "agents": {}, "rules": []}
    except (OSError, ValueError) as exc:  # unreadable rules must not turn into "everything is allowed"
        raise DriverError("validation", f"{path()} cannot be read: {exc}") from exc
    if not isinstance(stored, dict) or stored.get("version") != 1:
        raise DriverError("format_unsupported", f"{path()} was written by a newer AV Driver")
    if not _well_formed(stored.get("agents"), stored.get("rules")):
        raise DriverError("validation", f"{path()} is damaged: an agent or a rule has the wrong form")
    return stored


def _well_formed(known: Any, rules: Any) -> bool:
    return (isinstance(known, dict) and isinstance(rules, list)
            and all(isinstance(a, dict) and isinstance(a.get("hash"), str) and a["hash"].isascii()
                    and "created" in a and "expires" in a and isinstance(a["expires"], (int, float, type(None)))
                    for a in known.values())
            and all(isinstance(r, dict) and isinstance(r.get("agent"), str) and isinstance(r.get("mount"), str)
                    and isinstance(r.get("allow"), bool) and "mode" in r and (r["mode"] is None or r["mode"] in list(agents.MODES))
                    for r in rules))


def _save(stored: dict[str, Any]) -> None:
    driver_home().mkdir(parents=True, exist_ok=True)
    atomic_write_json(path(), stored)


def _digest(token: str) -> str:
    return hashlib.scrypt(token.encode(), salt=b"av-driver-agent", n=2**10, r=8, p=1, dklen=32).hex()


def _refuse_agents() -> None:
    if os.environ.get(TOKEN_ENV):
        raise DriverError("access_denied", "an agent cannot change who may do what")


def create(name: str, expires_days: float | None = None, improver: str | None = None) -> dict[str, Any]:
    """A new agent. The token is returned once; only its hash is kept."""
    _refuse_agents()
    if not _NAME.match(name):
        raise DriverError("validation", f"'{name}' is not an agent name: letters, digits, '-', '_' and '.'")
    stored = _load()
    if name in stored["agents"]:
        raise DriverError("name_conflict", f"there is an agent '{name}' already: revoke it first")
    token = PREFIX + secrets.token_urlsafe(32)
    expires = None if expires_days is None else time.time() + expires_days * 86400
    stored["agents"][name] = {"hash": _digest(token), "created": time.time(), "expires": expires,
                             **({"improver": improver} if improver else {})}
    _save(stored)
    return {"name": name, "token": token, "expires": expires}


def revoke(name: str) -> None:
    """Ends the agent's token and removes its rules."""
    _refuse_agents()
    stored = _load()
    if stored["agents"].pop(name, None) is None:
        raise DriverError("not_found", f"no agent is named '{name}'")
    stored["rules"] = [r for r in stored["rules"] if r["agent"] != name]
    _save(stored)


def listing() -> list[dict[str, Any]]:
    now = time.time()
    return [{"name": name, "created": a["created"], "expires": a["expires"],
             "expired": a["expires"] is not None and a["expires"] <= now} for name, a in sorted(_load()["agents"].items())]


def rules() -> list[dict[str, Any]]:
    return list(_load()["rules"])


def set_rule(agent: str, mount: str, allow: bool, mode: str | None = None) -> dict[str, Any]:
    _refuse_agents()
    stored = _load()
    if agent not in stored["agents"]:
        raise DriverError("not_found", f"no agent is named '{agent}'; create it with: av driver agent create {agent}")
    if mode is not None and mode not in agents.MODES:
        raise DriverError("validation", f"mode is one of: {', '.join(agents.MODES)}")
    if not mount:
        raise DriverError("validation", "name the mount: a name, a label like team=vision, a path or a pattern with *")
    rule = {"agent": agent, "mount": mount, "allow": allow, "mode": mode}
    stored["rules"] = [r for r in stored["rules"] if (r["agent"], r["mount"], r["allow"]) != (agent, mount, allow)] + [rule]
    _save(stored)
    return rule


def who(token: str) -> str | None:
    """The agent whose token this is, None for a wrong or expired one."""
    digest, now, found = _digest(token), time.time(), None
    for name, agent in _load()["agents"].items():
        if hmac.compare_digest(agent["hash"], digest) and (agent["expires"] is None or agent["expires"] > now):
            found = name
    return found


def allowed(agent: str | None, targets: Sequence[str], mode: int, frozen: bool = False) -> bool:
    """`targets` are what a mount is known by: its name, its labels and its path."""
    matching = [(bool(r["allow"]), None if r["mode"] is None else agents.MODES[r["mode"]]) for r in _load()["rules"]
                if r["agent"] == agent and any(fnmatch.fnmatchcase(target, r["mount"]) for target in targets if target)]
    return agents.decide(agent is not None, frozen, mode, matching)


def improver_of(agent: str) -> str | None:
    """The improver version this agent works for, when it was created for one."""
    found = _load()["agents"].get(agent, {}).get("improver")
    return None if found is None else str(found)


def refuse(agent: str | None, targets: Sequence[str], action: str, why: str) -> DriverError:
    """Writes the refusal down and returns the error to raise."""
    record = {"time": time.time(), "agent": agent, "action": action, "targets": [t for t in targets if t], "allowed": False}
    audit_path().parent.mkdir(parents=True, exist_ok=True)
    with open(audit_path(), "a", encoding="utf-8") as handle:
        handle.write(json.dumps(record) + "\n")
    if agent is None:
        return DriverError("access_denied", "the agent token is not valid")
    return DriverError("access_denied", f"agent '{agent}' may not {action} {next((t for t in targets if t), 'this')}{why}")


def require(token: str, targets: Sequence[str], mode: int, action: str, frozen: bool = False) -> str:
    """The agent's name, or `access_denied`. Refusals are written down."""
    agent = who(token)
    if allowed(agent, targets, mode, frozen):
        assert agent is not None
        return agent
    why = " while the project is frozen (`av freeze off` ends that)" if frozen and mode > agents.READ else ""
    raise refuse(agent, targets, action, why)
