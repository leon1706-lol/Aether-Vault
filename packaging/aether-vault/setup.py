"""`aether-vault`: AV Main. Carries `av_main` and the area folders AV Lite does not install (`MAIN_ONLY` of
`av_areas/registry.py`); everything else ships in `aether-vault-lite`, pinned to this version."""
import ast
import json
import shutil
import sys
from pathlib import Path

from setuptools import setup

HERE = Path(__file__).resolve().parent


def project_version() -> str:
    pkg_info = HERE / "PKG-INFO"  # an sdist carries its version; a checkout asks git
    if pkg_info.is_file():
        for line in pkg_info.read_text(encoding="utf-8").splitlines():
            if line.startswith("Version: "):
                return line[len("Version: "):].strip()
    from setuptools_scm import get_version

    return get_version(root="../..", relative_to=__file__, fallback_version="0.0.0.dev0",
                       git_describe_command=["git", "describe", "--dirty", "--tags", "--long", "--match", "v[0-9]*"])


def requirements(version: str) -> tuple[list[str], dict[str, list[str]]]:
    spec = json.loads((HERE / "deps.json").read_text(encoding="utf-8"))
    extras: dict[str, list[str]] = {}
    for name, items in spec["extras"].items():
        extras[name] = [dep for item in items for dep in (spec["extras"][item[1:]] if item.startswith("@") else [item])]
    extras["all"] = sorted({dep for items in extras.values() for dep in items})
    extras["driver"] = []  # AV Main already installs AV Driver; the extra only keeps `aether-vault[driver]` valid
    return [f"aether-vault-lite=={version}", "aether-vault-driver>=1,<2", *spec["main"]], extras


def main_only(tree: Path) -> list[str]:
    """The package names only this wheel carries, read from the generated registry without importing it."""
    for node in ast.parse((tree / "av_areas" / "registry.py").read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and node.targets[0].id == "MAIN_ONLY":
            return list(ast.literal_eval(node.value))
    return []


def area_folders(here: Path = HERE) -> list[str]:
    """Copies those folders from the source tree next to this file, where a wheel and an sdist can take them, and
    returns their packages. An sdist already holds the copy and has no source tree."""
    tree, stage = here.parents[1] / "python", here / "_areas"
    if (tree / "av_areas" / "registry.py").is_file():
        shutil.rmtree(stage, ignore_errors=True)
        for part in main_only(tree):
            shutil.copytree(tree.joinpath(*part.split(".")), stage.joinpath(*part.split(".")[1:]),
                            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    found = (init.parent.relative_to(stage).parts for init in stage.rglob("__init__.py"))
    return sorted(".".join(("av_areas", *parts)) for parts in found)


if __name__ == "__main__":
    _version = project_version()
    _install, _extras = requirements(_version)
    # an editable install leaves the folders to the source tree, which the editable AV Lite already has on its path
    _areas = [] if "editable_wheel" in sys.argv else area_folders()
    setup(version=_version, install_requires=_install, extras_require=_extras, packages=["av_main", *_areas],
          package_dir={name: "_areas/" + "/".join(name.split(".")[1:]) for name in _areas})
