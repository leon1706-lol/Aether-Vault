"""`aether-vault`: AV Main. Owns only `av_main`; all code ships in `aether-vault-lite`, pinned to this version."""
import json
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


if __name__ == "__main__":
    _version = project_version()
    _install, _extras = requirements(_version)
    setup(version=_version, install_requires=_install, extras_require=_extras)
