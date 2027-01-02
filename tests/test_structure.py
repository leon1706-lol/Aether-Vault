"""The architecture of `development/architecture.md` as rules. What breaks a rule today is listed in
`tests/golden/structure_debt.json`; the list only gets shorter. `AV_UPDATE_GOLDEN=1` rewrites it after a step that
removed entries, never to admit a new one."""
from __future__ import annotations

import ast
import json
import os
from functools import lru_cache
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PYTHON = ROOT / "python"
DEBT = Path(__file__).parent / "golden" / "structure_debt.json"

#: Layer of each package; a module imports only from lower layers, and from its own package.
LAYERS = {"av_core": 1, "av_engine": 2, "av_areas": 3, "av_integrations": 3,
          "av_cli": 4, "av_sdk": 4, "av_server": 4,
          "av_plugins": 5}  # written like user code: on top of the public SDK, and nothing imports them
NEW_LAYERS = ("av_core", "av_engine", "av_areas")
MAX_LINES = 600
NETWORK = {"requests", "httpx", "urllib.request", "http.client", "aiohttp"}
#: the web access to the registry itself: its client, its account and sign-in routes and the renewal of a stored sign-in
REGISTRY_ACCESS = {"av_engine.remote", "av_engine.client", "av_engine.client_objects", "av_engine.accounts_store",
                   "av_engine.account_api", "av_engine.sso"}
CLOCK = {("time", "time"), ("time", "monotonic"), ("datetime", "now"), ("datetime", "utcnow"), ("datetime", "today"),
         ("date", "today")}


def package_of(module: str) -> str | None:
    """The part of `module` that has a layer: an area is its own package."""
    parts = module.split(".")
    if parts[:2] == ["av_integrations", "core"]:
        return "av_engine"  # the engine has two folders
    if parts[0] == "av_areas" and len(parts) > 1:
        return ".".join(parts[:2])
    return parts[0] if parts[0] in LAYERS else None


def layer_of(package: str) -> int:
    return LAYERS[package if package in LAYERS else package.split(".")[0]]


def module_name(path: Path) -> str:
    parts = list(path.relative_to(PYTHON).with_suffix("").parts)
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def imports_of(path: Path, tree: ast.AST) -> set[str]:
    """Every module `path` imports, at the top or inside a function, relative ones resolved."""
    package = module_name(path).split(".")
    if path.name != "__init__.py":
        package = package[:-1]
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = package[:len(package) - node.level + 1] if node.level else []
            base = ".".join(base + ([node.module] if node.module else []))
            for alias in node.names:
                inside = PYTHON / Path(*f"{base}.{alias.name}".split("."))
                found.add(f"{base}.{alias.name}" if inside.is_dir() or inside.with_suffix(".py").is_file() else base)
    return found


def is_alias(tree: ast.Module) -> bool:
    """An old name that only points at the moved module."""
    return bool(tree.body) and ast.unparse(tree.body[-1]) == "sys.modules[__name__] = _moved"


#: A file of an area that may use one frame, because it is the part of the area that frame shows.
FRAME_PARTS = {"command": "av_cli", "sdk": "av_sdk", "server": "av_server"}


def allowed(module: str, own: str, target: str, other: str) -> bool:
    """The imports the layers alone would forbid: an area's own frame parts, another area's service, and between two
    server parts also the other area's server service."""
    parts = module.split(".")
    if target == "av_areas.registry":  # generated plain data without imports of its own
        return True
    if own.startswith("av_areas.") and len(parts) > 2 and FRAME_PARTS.get(parts[2]) == other:
        return True
    if own == "av_areas.integrations" and other == "av_integrations":  # the area is the surface of that package
        return True
    if not (other.startswith("av_areas.") and layer_of(own) == 3):
        return False
    wanted = target.split(".")[2:]
    return wanted[:1] == ["service"] or (parts[2:3] == ["server"] and wanted[:2] == ["server", "service"])


def violations(path: Path, source: str) -> dict[str, set[str]]:
    tree = ast.parse(source)
    if is_alias(tree):
        return {}
    module, name = module_name(path), path.relative_to(ROOT).as_posix()
    own = package_of(module)
    found: dict[str, set[str]] = {}

    def add(rule: str, detail: str = "") -> None:
        found.setdefault(rule, set()).add(f"{name} {detail}".strip())

    imported = imports_of(path, tree)
    for target in imported:
        other = package_of(target)
        if own and other and other != own and layer_of(other) >= layer_of(own) and not allowed(module, own, target, other):
            add("imports", f"-> {other}")
    if any(isinstance(node, ast.ImportFrom) and any(a.name == "*" for a in node.names) for node in ast.walk(tree)):
        add("star imports")
    if module.split(".")[0] in NEW_LAYERS:
        if source.count("\n") > MAX_LINES and module != "av_areas.registry":  # generated from the areas
            add("too long")
        if path.stem == "service" or path.parent.name == "service":
            if "click" in imported or any(isinstance(n, ast.Call) and getattr(n.func, "id", "") == "print"
                                          for n in ast.walk(tree)):
                add("service prints or uses click")
        if path.stem == "rules" or path.parent.name == "rules":
            calls = {(getattr(n.func.value, "id", getattr(n.func.value, "attr", "")), n.func.attr)
                     for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}
            if calls & CLOCK:
                add("rules read the clock")
        if NETWORK & imported and module not in REGISTRY_ACCESS:
            add("network outside the safe web access")
    return found


@lru_cache
def current() -> dict[str, list[str]]:
    total: dict[str, set[str]] = {}
    for path in sorted(PYTHON.rglob("*.py")):
        if "migrations" in path.parts or path.name == "_version.py":
            continue
        for rule, items in violations(path, path.read_text(encoding="utf-8")).items():
            total.setdefault(rule, set()).update(items)
    return {rule: sorted(items) for rule, items in sorted(total.items())}


def test_no_new_break_of_the_architecture():
    now = current()
    if os.environ.get("AV_UPDATE_GOLDEN"):
        DEBT.write_bytes((json.dumps(now, indent=1) + "\n").encode("utf-8"))
    debt = json.loads(DEBT.read_text(encoding="utf-8"))
    new = {rule: sorted(set(items) - set(debt.get(rule, []))) for rule, items in now.items()}
    assert not {rule: items for rule, items in new.items() if items}, "breaks the architecture"
    gone = {rule: sorted(set(items) - set(now.get(rule, []))) for rule, items in debt.items()}
    assert not {rule: items for rule, items in gone.items() if items}, "fixed: remove from structure_debt.json"


PLANTED = {
    "imports": ("python/av_core/x.py", "def f():\n    from av_cli import core\n"),
    "star imports": ("python/av_engine/x.py", "from av_core.errors import *\n"),
    "too long": ("python/av_areas/a/big.py", "x = 1\n" * (MAX_LINES + 1)),
    "service prints or uses click": ("python/av_areas/a/service.py", "def f():\n    print(1)\n"),
    "rules read the clock": ("python/av_areas/a/rules.py", "import datetime\nNOW = datetime.datetime.now()\n"),
    "network outside the safe web access": ("python/av_areas/a/service.py", "import requests\n"),
}


@pytest.mark.parametrize("rule", sorted(PLANTED))
def test_each_rule_finds_a_planted_break(rule):
    name, source = PLANTED[rule]
    assert rule in violations(ROOT / name, source)


def test_an_area_may_use_a_frame_only_in_its_part_for_that_frame():
    for part, frame in FRAME_PARTS.items():
        inside = f"python/av_areas/a/{part}/x.py"
        assert violations(ROOT / inside, f"from {frame} import x\n") == {}
        assert "imports" in violations(ROOT / "python/av_areas/a/service/x.py", f"from {frame} import x\n")
    assert violations(ROOT / "python/av_areas/a/service/x.py", "from av_areas.b.service import x\n") == {}


def test_only_the_integrations_area_may_use_the_integrations_package():
    assert violations(ROOT / "python/av_areas/integrations/service/x.py", "from av_integrations import adapters\n") == {}
    assert "imports" in violations(ROOT / "python/av_areas/a/service/x.py", "from av_integrations import adapters\n")


def test_areas_are_separate_packages_and_aliases_do_not_count():
    assert "imports" in violations(ROOT / "python/av_areas/a/service.py", "from av_areas.b import service\n")
    assert violations(ROOT / "python/av_areas/a/service.py", "from av_core import errors\nfrom . import rules\n") == {}
    alias = "import sys\n\nfrom av_engine import index as _moved\n\nsys.modules[__name__] = _moved\n"
    assert violations(ROOT / "python/av_core/x.py", alias) == {}
