#!/usr/bin/env python3
"""The CLI as data for the desktop app: `webui/src/lib/cliManifest.json` (forms, palette, the bridge's allow-list)
and `docs/reference/desktop-parity.md`.

A command belongs to a section of the app's Commands screen or has a written reason why the app does not run it; a
command with neither makes this script (and its test) fail. `--check` writes nothing and exits 1 when stale."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "webui" / "src" / "lib" / "cliManifest.json"
PARITY = ROOT / "docs" / "reference" / "desktop-parity.md"

#: Section of the Commands screen -> the top-level commands shown there.
SECTIONS: dict[str, tuple[str, ...]] = {
    "Work": ("init", "clone", "status", "add", "unstage", "rm", "commit", "push", "pull", "fetch", "diff", "log",
             "show", "checkout", "switch", "restore", "reset", "revert", "merge", "branch", "tag", "stash", "reflog", "graph",
             "verify", "ls-files", "ls-tree", "file", "list-meta", "gc", "remote", "config", "stats", "doctor", "update",
             "fsck", "edition", "capabilities", "upgrade", "hardware"),
    "Runs": ("run", "compare", "sweep", "lineage", "search", "replay", "replay-actions", "env", "repro", "context",
             "handoff"),
    "Policies": ("policy", "promote", "review", "critique", "freeze", "canary", "budget"),
    "Improvement loop": ("improver", "eval", "task", "plan", "strategy", "lessons", "blackboard", "sandbox",
                         "scheduler", "tools", "incident"),
    "Team": ("tenant", "user", "role", "token", "idp", "scim", "add-user", "remove-user", "list-users", "auth",
             "comment", "alerts"),
    "Cloud and billing": ("cloud", "billing", "trial", "license", "support", "support-bundle", "device", "account",
                          "whoami", "logout", "project", "trash", "hold", "storage", "page"),
    "Operations": ("admin", "backend", "bridge", "connection", "plugin", "daemon", "driver", "fs", "quiet", "secrets", "webhooks", "registry", "audit", "compliance"),
    "Research": ("inspect", "card", "units", "aero", "physics", "math", "quant", "migrate", "import-lightning",
                 "import-mlflow", "import-pytorch", "import-transformers", "ask", "prove", "docs"),
}
#: Command (or group) -> why the app does not run it. These are not in the bridge's allow-list either.
EXEMPT = {
    "owner": "the owner's key stays in a terminal; the app's admin screen covers the dashboard",
    "watch": "runs until stopped and streams output",
    "webui": "starts the web UI the app already is",
    "test": "developer tool for this repository",
    "benchmark": "developer tool for this repository",
    "completion": "shell setup",
    "help": "the screen itself shows each command's help",
    "login": "signing in is the Account screen",
    "account pin": "the Account screen asks for the PIN itself, so it never passes through a command line",
    "account unlock": "the Account screen asks for the PIN itself",
    "account stay-signed-in": "the Account screen asks for the PIN itself",
}
#: Asked in a native window before they run.
DESTRUCTIVE_WORDS = {"delete", "remove", "revoke", "purge", "empty", "reset", "rm", "restore", "prune", "drop", "gc",
                     "clear", "suspend", "cancel", "disconnect", "rollback", "apply", "revert", "checkout", "incident",
                     "remove-user", "stop", "pop", "discard", "rotate", "withdraw", "connect", "migrate", "publish", "upgrade", "uninstall", "release"}


def exemption(path: list[str]) -> str | None:
    return next((EXEMPT[" ".join(path[:n])] for n in range(len(path), 0, -1) if " ".join(path[:n]) in EXEMPT), None)


def section(path: list[str]) -> str | None:
    return next((name for name, commands in SECTIONS.items() if path[0] in commands), None)


def parameter(param) -> dict | None:
    import click

    if getattr(param, "hidden", False) or param.name == "help":
        return None
    kind = "option" if isinstance(param, click.Option) else "argument"
    if isinstance(param.type, click.Choice):
        type_name, choices = "choice", list(param.type.choices)
    else:
        choices = None
        type_name = {"integer": "int", "integer range": "int", "float": "float", "float range": "float",
                     "file": "path", "path": "path", "directory": "path", "filename": "path"}.get(
            param.type.name.lower(), "text")
    if getattr(param, "is_flag", False):
        type_name = "flag"
    elif getattr(param, "count", False):
        type_name = "int"
    out = {"name": param.name, "kind": kind, "type": type_name, "required": bool(param.required),
           "multiple": bool(param.multiple or param.nargs == -1)}
    if kind == "option":
        longest = max(param.opts, key=len)
        out.update(flag=longest, help=(param.help or "").strip())
    if choices:
        out["choices"] = choices
    return out


def commands() -> list[dict]:
    import click

    sys.path.insert(0, str(ROOT / "python"))
    from av_engine import editions
    from av_cli.main import cli

    found: list[dict] = []

    def walk(command, path: list[str], context) -> None:
        if isinstance(command, click.Group):
            for name in command.list_commands(context):
                sub = command.get_command(context, name)
                walk(sub, path + [name], click.Context(sub, info_name=name, parent=context))
            if not (command.invoke_without_command and path):
                return
        why = exemption(path)
        found.append({"path": path, "help": command.get_short_help_str(200),
                      "params": [p for p in map(parameter, command.params) if p],
                      "destructive": bool(DESTRUCTIVE_WORDS & {path[-1], path[0]}),
                      "bridge": why is None, "section": None if why else section(path), "exempt": why,
                      "edition": "lite" if editions.is_lite_command(*path[:2]) else "main"})

    walk(cli, [], click.Context(cli, info_name="av"))
    return sorted(found, key=lambda c: c["path"])


def unplaced(found: list[dict]) -> list[str]:
    return [" ".join(c["path"]) for c in found if not c["section"] and not c["exempt"]]


def manifest_text(found: list[dict]) -> str:
    return json.dumps({"sections": list(SECTIONS), "commands": found}, indent=1, ensure_ascii=False) + "\n"


def parity_text(found: list[dict]) -> str:
    lines = ["# Desktop app and CLI parity", "",
             "Generated by `python scripts/build_cli_manifest.py`; do not edit. The desktop app's Commands screen and "
             "palette (Ctrl+K) run every command below through `av --output json`, never through a shell.", ""]
    for name in SECTIONS:
        lines += [f"## {name}", ""] + [
            f"- `av {' '.join(c['path'])}`{' (asks first)' if c['destructive'] else ''}"
            for c in found if c["section"] == name] + [""]
    lines += ["## Not run by the app", "", "| Command | Why |", "|---|---|"]
    lines += [f"| `av {' '.join(c['path'])}` | {c['exempt']} |" for c in found if c["exempt"]]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="exit 1 when the files are out of date; write nothing")
    args = parser.parse_args(argv)
    found = commands()
    if unplaced(found):
        print("commands without a section or an exemption: " + ", ".join(unplaced(found)))
        return 1
    stale = []
    for path, text in ((MANIFEST, manifest_text(found)), (PARITY, parity_text(found))):
        current = path.read_bytes().replace(b"\r\n", b"\n").decode() if path.exists() else ""
        if current == text:
            continue
        stale.append(path.name)
        if not args.check:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(text.encode("utf-8"))
    for name in stale:
        print(("stale: " if args.check else "wrote ") + name)
    return 1 if args.check and stale else 0


if __name__ == "__main__":
    sys.exit(main())
