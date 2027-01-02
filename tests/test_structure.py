"""The architecture of `development/architecture.md` as rules, without exceptions except generated files. Each rule is
proven by a planted break."""
from __future__ import annotations

import ast
from functools import lru_cache
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PYTHON = ROOT / "python"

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


def module_name(path: Path, python: Path = PYTHON) -> str:
    parts = list(path.relative_to(python).with_suffix("").parts)
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def imports_of(path: Path, tree: ast.AST, python: Path = PYTHON) -> set[str]:
    """Every module `path` imports, at the top or inside a function, relative ones resolved."""
    package = module_name(path, python).split(".")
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
                inside = python / Path(*f"{base}.{alias.name}".split("."))
                found.add(f"{base}.{alias.name}" if inside.is_dir() or inside.with_suffix(".py").is_file() else base)
    return found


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


def test_nothing_breaks_the_architecture():
    assert current() == {}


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


def test_areas_are_separate_packages():
    assert "imports" in violations(ROOT / "python/av_areas/a/service.py", "from av_areas.b import service\n")
    assert violations(ROOT / "python/av_areas/a/service.py", "from av_core import errors\nfrom . import rules\n") == {}


#: What an area folder may hold (A0.2). A name without `.py` is the folder the file grows into.
AREA_FILES = {"__init__.py", "README.md", "area.py", "contracts.py", "rules.py", "rules", "service.py", "service", "adapters",
              "command.py", "command", "sdk.py", "sdk", "server"}
AREA_NEEDS = ("__init__.py", "README.md", "area.py")


def declared_needs(declaration: str) -> tuple[str, ...]:
    """The `needs` of an `area.py`, read without importing it."""
    for node in ast.walk(ast.parse(declaration)):
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "Area":
            for keyword in node.keywords:
                if keyword.arg == "needs":
                    return tuple(ast.literal_eval(keyword.value))
    return ()


def uses_areas(root: Path, area: Path) -> set[str]:
    """The other areas whose modules the area imports."""
    found = set()
    for path in area.rglob("*.py"):
        for target in imports_of(path, ast.parse(path.read_text(encoding="utf-8")), root / "python"):
            parts = target.split(".")
            if parts[0] == "av_areas" and len(parts) > 1 and parts[1] not in (area.name, "registry"):
                found.add(parts[1])
    return found


def circle(needs: dict[str, tuple[str, ...]]) -> list[str]:
    """One circle in `needs`, empty when there is none."""
    seen: set[str] = set()

    def walk(name: str, path: list[str]) -> list[str]:
        if name in path:
            return path[path.index(name):] + [name]
        if name in seen:
            return []
        seen.add(name)
        for other in needs.get(name, ()):
            if found := walk(other, [*path, name]):
                return found
        return []

    for name in sorted(needs):
        if found := walk(name, []):
            return found
    return []


def area_problems(root: Path) -> list[str]:
    """What is wrong with the areas as folders: their files, that they are complete, and what they may need."""
    found, needs = [], {}
    areas = sorted(p for p in (root / "python" / "av_areas").iterdir() if p.is_dir() and p.name != "__pycache__")
    for area in areas:
        entries = {p.name for p in area.iterdir() if p.name != "__pycache__"}
        found += [f"{area.name}: {name} is not a file an area has" for name in sorted(entries - AREA_FILES)]
        found += [f"{area.name}: {name} is missing" for name in AREA_NEEDS if name not in entries]
        if not list((root / "tests" / "areas" / area.name).glob("test_*.py")):
            found.append(f"{area.name}: tests/areas/{area.name}/ has no test")
        if "area.py" in entries:
            needs[area.name] = declared_needs((area / "area.py").read_text(encoding="utf-8"))
            for other in sorted(uses_areas(root, area) - set(needs[area.name])):
                found.append(f"{area.name}: uses {other} without naming it in needs")
    if around := circle(needs):
        found.append(f"areas need each other in a circle: {' -> '.join(around)}")
    return found


def test_the_areas_are_whole_and_need_what_they_use():
    assert area_problems(ROOT) == []


def _planted(root: Path, name: str, needs: tuple[str, ...] = (), service: str = "") -> Path:
    area = root / "python" / "av_areas" / name
    area.mkdir(parents=True)
    (area / "__init__.py").write_text("")
    (area / "README.md").write_text("# x\n")
    (area / "area.py").write_text(f"AREA = Area(name={name!r}, edition='lite', needs={needs!r})\n")
    (area / "service.py").write_text(service)
    (root / "tests" / "areas" / name).mkdir(parents=True)
    (root / "tests" / "areas" / name / "test_x.py").write_text("")
    return area


def test_each_area_rule_finds_a_planted_break(tmp_path):
    one = _planted(tmp_path, "one", service="from av_areas.two import service\n")
    two = _planted(tmp_path, "two")
    assert area_problems(tmp_path) == ["one: uses two without naming it in needs"]
    (one / "area.py").write_text("AREA = Area(name='one', edition='lite', needs=('two',))\n")
    assert area_problems(tmp_path) == []
    (two / "area.py").write_text("AREA = Area(name='two', edition='lite', needs=('one',))\n")
    assert area_problems(tmp_path) == ["areas need each other in a circle: one -> two -> one"]
    (two / "area.py").write_text("AREA = Area(name='two', edition='lite')\n")
    (two / "helpers.py").write_text("")
    (two / "README.md").unlink()
    (tmp_path / "tests" / "areas" / "two" / "test_x.py").unlink()
    assert area_problems(tmp_path) == ["two: helpers.py is not a file an area has", "two: README.md is missing",
                                       "two: tests/areas/two/ has no test"]
