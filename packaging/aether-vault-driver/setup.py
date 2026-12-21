"""`aether-vault-driver`: AV Driver. Its own version (the `VERSION` file) and release lifecycle, `driver-v*` tags.
Depends on AV Lite; never on AV Main."""
from pathlib import Path

from setuptools import setup

HERE = Path(__file__).resolve().parent

if __name__ == "__main__":
    version = (HERE / "VERSION").read_text(encoding="utf-8").strip()
    setup(version=version, install_requires=["aether-vault-lite>=1.15,<2"])
