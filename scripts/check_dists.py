#!/usr/bin/env python3
"""Checks the release artifacts of the distributions against each other before they are published.

    python scripts/check_dists.py DIST_DIR

`aether-vault-lite` must carry the code and no AV Main dependency; `aether-vault` must be only the `av_main` marker
and the area folders AV Lite does not carry (`MAIN_ONLY` of av_areas/registry.py),
pin exactly the same version of the lite distribution, require `aether-vault-driver>=1,<2` and share no installed file
with it. When an `aether-vault-driver` wheel is present it must have its own version, require only AV Lite (never AV Main),
install only `av_driver` and `av_driver_core`, and share no file with the others. `aether-vault-lite` must require
the plugin SDK, whose wheel (when present) requires nothing and installs only `av_plugin_sdk`."""
from __future__ import annotations

import ast
import json
import re
import sys
import zipfile
from email.parser import Parser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DRIVER_RANGE = "aether-vault-driver>=1,<2"
LITE_RANGE = "aether-vault-lite>=1.16,<2"
SDK_RANGE = "aether-vault-plugin-sdk>=1.0,<2"
MAIN_DEPS = json.loads((ROOT / "packaging" / "aether-vault" / "deps.json").read_text(encoding="utf-8"))["main"]


def _is_lite_range(requirement: str) -> bool:
    """`aether-vault-lite>=1.16,<2`; a build before the 1.15 tag asks for its own unreleased AV Lite instead."""
    text = requirement.replace(" ", "")
    if not text.startswith("aether-vault-lite"):
        return False
    bounds = set(text[len("aether-vault-lite"):].split(","))
    floors = [b[2:] for b in bounds if b.startswith(">=")]
    return len(bounds) == 2 and "<2" in bounds and len(floors) == 1 and (floors[0] == "1.16" or ".dev" in floors[0])


def _name(requirement: str) -> str:
    return re.match(r"[A-Za-z0-9._-]+", requirement).group(0).lower().replace("_", "-")


def _requires(requirements: list[str], wanted: str) -> bool:
    """Whether `wanted` is among them; built metadata writes the version bounds in another order (`<2,>=1`)."""
    def parts(requirement: str) -> tuple[str, set[str]]:
        text = requirement.replace(" ", "")
        name = _name(text)
        return name, set(text[len(name):].split(","))

    return parts(wanted) in [parts(r) for r in requirements]


def main_only_folders() -> tuple[str, ...]:
    """The area folders only `aether-vault` may install, as paths inside a wheel."""
    registry = ROOT / "python" / "av_areas" / "registry.py"
    for node in ast.parse(registry.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and node.targets[0].id == "MAIN_ONLY":
            return tuple(part.replace(".", "/") + "/" for part in ast.literal_eval(node.value))
    return ()


def read_wheel(path: Path) -> tuple[str, str, list[str], list[str]]:
    """(distribution name, version, requirements without extras, installed file paths)."""
    with zipfile.ZipFile(path) as wheel:
        names = wheel.namelist()
        meta = Parser().parsestr(wheel.read(next(n for n in names if n.endswith(".dist-info/METADATA"))).decode())
    requires = [r for r in (meta.get_all("Requires-Dist") or []) if "extra ==" not in r]
    installed = [n for n in names if ".dist-info/" not in n and not n.endswith("/")]
    return _name(meta["Name"]), meta["Version"], requires, installed


def problems(dist_dir: Path) -> list[str]:
    wheels = [read_wheel(p) for p in sorted(dist_dir.glob("*.whl"))]
    lite = [w for w in wheels if w[0] == "aether-vault-lite"]
    meta = [w for w in wheels if w[0] == "aether-vault"]
    driver = [w for w in wheels if w[0] == "aether-vault-driver"]
    sdk = [w for w in wheels if w[0] == "aether-vault-plugin-sdk"]
    found: list[str] = []
    if not lite:
        found.append("no aether-vault-lite wheel")
    if len(meta) != 1:
        found.append(f"expected exactly one aether-vault wheel, found {len(meta)}")
    sdists = sorted(p.name for p in dist_dir.glob("*.tar.gz"))
    for prefix in ("aether_vault_lite-", "aether_vault-"):
        if not any(n.startswith(prefix) for n in sdists):
            found.append(f"no sdist starting with {prefix}")
    if driver and not any(n.startswith("aether_vault_driver-") for n in sdists):
        found.append("no sdist starting with aether_vault_driver-")
    if len({w[1] for w in driver}) > 1:  # one version, built once per platform and Python
        found.append(f"aether-vault-driver wheels of different versions: {sorted({w[1] for w in driver})}")
    if not lite or len(meta) != 1:
        return found
    _, version, requires, installed = meta[0]
    if not _requires(requires, DRIVER_RANGE):
        found.append(f"aether-vault does not require {DRIVER_RANGE}: {requires}")
    if any(w[1] != version for w in lite):
        found.append(f"versions differ: aether-vault {version}, lite {sorted({w[1] for w in lite})}")
    if f"aether-vault-lite=={version}" not in [r.replace(" ", "") for r in requires]:
        found.append(f"aether-vault does not require aether-vault-lite=={version}: {requires}")
    areas = main_only_folders()
    stray = [n for n in installed if not n.startswith(("av_main/", *areas))]
    if stray:
        found.append(f"aether-vault installs more than av_main and its own areas: {stray[:5]}")
    missing = [folder for folder in areas if not any(n.startswith(folder) for n in installed)]
    if missing:
        found.append(f"aether-vault lacks the areas only it carries: {missing}")
    for _, _, _, lite_installed in lite:
        doubled = [n for n in lite_installed if areas and n.startswith(areas)]
        if doubled:
            found.append(f"aether-vault-lite carries folders of AV Main: {doubled[:5]}")
    for _, _, lite_requires, lite_installed in lite:
        heavy = sorted({_name(r) for r in lite_requires} & {_name(r) for r in MAIN_DEPS})
        if heavy:
            found.append(f"aether-vault-lite requires AV Main packages: {heavy}")
        shared = sorted(set(lite_installed) & set(installed))
        if shared:
            found.append(f"both distributions install: {shared[:5]}")
        if _name(DRIVER_RANGE) in {_name(r) for r in lite_requires}:
            found.append("aether-vault-lite requires the driver; it must stay optional (extra `driver`)")
    if any(not _requires(w[2], SDK_RANGE) for w in lite):
        found.append(f"aether-vault-lite does not require {SDK_RANGE}")
    for _, _, sdk_requires, sdk_installed in sdk:  # Apache-2.0 and standard library only
        if sdk_requires:
            found.append(f"aether-vault-plugin-sdk has requirements: {sdk_requires}")
        stray = [n for n in sdk_installed if not n.startswith("av_plugin_sdk/")]
        if stray:
            found.append(f"aether-vault-plugin-sdk installs more than av_plugin_sdk: {stray[:5]}")
    for _, _, driver_requires, driver_installed in driver:
        if not any(_is_lite_range(r) for r in driver_requires):
            found.append(f"aether-vault-driver does not require {LITE_RANGE}: {driver_requires}")
        if any(_name(r) == "aether-vault" for r in driver_requires):
            found.append("aether-vault-driver requires AV Main; it must depend on AV Lite only")
        stray = [n for n in driver_installed if not (n.startswith("av_driver/") or n.startswith("av_driver_core"))]
        if stray:
            found.append(f"aether-vault-driver installs more than av_driver: {stray[:5]}")
        shared = sorted(set(driver_installed) & (set(installed) | {n for w in lite for n in w[3]}))
        if shared:
            found.append(f"the driver shares files with another distribution: {shared[:5]}")
    return found


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    found = problems(Path(args[0]))
    for problem in found:
        print(f"check_dists: {problem}", file=sys.stderr)
    if not found:
        print("check_dists: the two distributions are consistent")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
