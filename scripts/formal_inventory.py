#!/usr/bin/env python3
"""Checks formal/inventory.json against the code: every top-level function of every module that is not a command
av_cli, av_sdk, av_server, av_plugins and av_integrations is either `spec:<Target>` (a Lean file under formal/AetherVaultFormal/)
or `excluded:<reason>`. Fails on a missing function, a stale entry, an unknown Lean target or reason, or a
`backlog` value. `--draft` prints a classified starting point (IO/third-party heuristics) for new functions."""
from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INVENTORY = ROOT / "formal" / "inventory.json"
LEAN_DIR = ROOT / "formal" / "AetherVaultFormal"
PACKAGES = ("av_core", "av_engine", "av_areas", "av_cli", "av_sdk", "av_server", "av_plugins", "av_integrations")
# (source root, packages below it): AV Driver is a separate distribution under packaging/.
SOURCES = ((ROOT / "python", PACKAGES), (ROOT / "packaging" / "aether-vault-driver", ("av_driver",)))
REASONS = {"io", "crypto-primitive", "third-party", "transcendental", "presentation", "platform", "tested"}

_IO_NAMES = {"open", "Path", "os", "subprocess", "shutil", "socket", "requests", "httpx", "urllib", "sys", "time", "datetime",
             "sqlite3", "tempfile", "threading", "asyncio", "select", "ctypes", "winreg", "platform", "click", "logging",
             "signal", "uuid", "random", "secrets", "client", "db", "session", "request", "await", "print",
             "input", "importlib", "webbrowser", "atexit", "multiprocessing", "concurrent", "fcntl", "msvcrt", "stat"}
_THIRD = {"np", "numpy", "torch", "sympy", "pandas", "pyarrow", "scipy", "pint", "cryptography", "jsonschema", "yaml",
          "sqlalchemy", "fastapi", "pydantic", "jwt", "nacl", "fernet", "Fernet", "hashlib", "hmac", "Ed25519PrivateKey"}


def is_command_part(path: Path) -> bool:
    """An area's `command.py` or `command/`: options in, printing out, like the `cmd_*.py` files."""
    return "av_areas" in path.parts and (path.name == "command.py" or path.parent.name == "command")


def modules() -> list[Path]:
    out: list[Path] = []
    for base, packages in SOURCES:
        for pkg in packages:
            for path in sorted((base / pkg).rglob("*.py")):
                rel = path.relative_to(base)
                if "migrations" in rel.parts or "__pycache__" in rel.parts:
                    continue
                if path.name.startswith("cmd_") or is_command_part(path) or path.name == "__init__.py" and not path.read_text(encoding="utf-8").strip():
                    continue
                out.append(path)
    return out


def dotted(path: Path) -> str:
    base = next(root for root, _ in SOURCES if root in path.parents)
    parts = list(path.relative_to(base).with_suffix("").parts)
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def functions(path: Path) -> list[ast.AST]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]


def scan() -> dict[str, list[str]]:
    return {dotted(p): [f.name for f in functions(p)] for p in modules() if functions(p)}


def _names(node: ast.AST) -> set[str]:
    found = {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}
    found |= {n.attr for n in ast.walk(node) if isinstance(n, ast.Attribute)}
    return found | ({"await"} if any(isinstance(n, (ast.Await, ast.AsyncFunctionDef)) for n in ast.walk(node)) else set())


def draft(known: dict) -> dict:
    out: dict[str, dict[str, str]] = {}
    for path in modules():
        rows = {}
        for fn in functions(path):
            old = known.get("modules", {}).get(dotted(path), {}).get(fn.name)
            if old:
                rows[fn.name] = old
                continue
            names = _names(fn)
            if names & _IO_NAMES:
                rows[fn.name] = "excluded:io"
            elif names & _THIRD:
                rows[fn.name] = "excluded:third-party"
            else:
                rows[fn.name] = "excluded:tested"
        if rows:
            out[dotted(path)] = rows
    return {"modules": out}


def check(inventory: dict) -> list[str]:
    problems: list[str] = []
    actual, recorded = scan(), inventory.get("modules", {})
    for module, names in actual.items():
        for name in names:
            if name not in recorded.get(module, {}):
                problems.append(f"missing: {module}.{name}")
    for module, rows in recorded.items():
        for name, value in rows.items():
            if name not in actual.get(module, []):
                problems.append(f"stale: {module}.{name}")
            kind, _, arg = str(value).partition(":")
            if kind == "spec":
                if not (LEAN_DIR / f"{arg}.lean").is_file():
                    problems.append(f"{module}.{name}: no Lean file for spec:{arg}")
            elif kind == "excluded":
                if arg not in REASONS:
                    problems.append(f"{module}.{name}: unknown reason '{arg}'")
            else:
                problems.append(f"{module}.{name}: '{value}' is neither spec: nor excluded: (no backlog)")
    return problems


def main(argv: list[str]) -> int:
    known = json.loads(INVENTORY.read_text(encoding="utf-8")) if INVENTORY.is_file() else {"modules": {}}
    if "--draft" in argv:
        INVENTORY.write_text(json.dumps(draft(known), indent=1, sort_keys=True) + "\n", encoding="utf-8")
        print(f"wrote {INVENTORY}")
        return 0
    problems = check(known)
    for p in problems:
        print(p)
    total = sum(len(v) for v in known.get("modules", {}).values())
    print(f"formal inventory: {total} functions, {len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
