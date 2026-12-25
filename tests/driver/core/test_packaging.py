"""How the three distributions fit together: versions, requirements and extras."""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

tomllib = pytest.importorskip("tomllib", reason="Python 3.11 reads pyproject.toml; 3.10 runs skip this file")

ROOT = Path(__file__).resolve().parents[3]
DRIVER = ROOT / "packaging" / "aether-vault-driver"
MAIN = ROOT / "packaging" / "aether-vault"


def load_setup(path: Path):
    spec = importlib.util.spec_from_file_location(f"setup_{path.name.replace('-', '_')}", path / "setup.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


def test_lite_never_requires_the_driver_and_offers_it_as_extras():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert not any("aether-vault-driver" in item for item in project["dependencies"])
    extras = project["optional-dependencies"]
    assert extras["driver"] == ["aether-vault-driver>=1,<2"]
    assert all(extras[name][0] == "aether-vault-driver>=1,<2" for name in ("driver-compute", "driver-container"))
    assert any(item.startswith("grpcio") for item in extras["driver-container"])


def test_main_requires_lite_at_its_own_version_and_the_driver_in_its_range():
    install, extras = load_setup(MAIN).requirements("1.15.0")
    assert "aether-vault-lite==1.15.0" in install and "aether-vault-driver>=1,<2" in install
    assert extras["driver"] == []
    assert "aether-vault-driver>=1,<2" not in sum((v for k, v in extras.items() if k != "driver"), [])


def test_the_driver_requires_lite_only_and_takes_its_version_from_its_own_file(monkeypatch):
    text = (DRIVER / "setup.py").read_text(encoding="utf-8")
    assert 'RELEASED_FLOOR = "1.15"' in text and "aether-vault-lite>={lite_floor()},<2" in text and "aether-vault>=" not in text and "aether-vault==" not in text
    assert (DRIVER / "VERSION").read_text(encoding="utf-8").strip() == "1.0.0"
    project = tomllib.loads((DRIVER / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert project["name"] == "aether-vault-driver" and "version" in project.get("dynamic", [])


def test_a_driver_tag_never_becomes_the_aether_vault_version(tmp_path):
    from setuptools_scm import get_version

    def git(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q")
    (tmp_path / "f").write_text("1")
    git("add", "f")
    git("commit", "-q", "-m", "one")
    git("tag", "v1.2.0")
    (tmp_path / "f").write_text("2")
    git("commit", "-q", "-am", "two")
    git("tag", "driver-v9.9.9")
    command = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["setuptools_scm"]["git_describe_command"]
    assert get_version(root=str(tmp_path), fallback_version="0", git_describe_command=command).startswith("1.2.1.dev1")
    assert get_version(root=str(tmp_path), fallback_version="0").startswith("9.9.")


def test_main_setup_asks_for_the_same_tag_filter():
    assert '"--match", "v[0-9]*"' in (MAIN / "setup.py").read_text(encoding="utf-8")


@pytest.mark.skipif(sys.platform == "win32" and not (ROOT / "venv").exists(), reason="needs the project environment")
def test_the_driver_package_imports_on_its_own():
    result = subprocess.run([sys.executable, "-c", "import av_driver, av_driver.api"],
                            capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr


def test_doctor_names_the_driver_when_it_is_installed(monkeypatch):
    from av_cli import cmd_edition, cmd_maintenance, editions

    lines = []
    monkeypatch.setattr(cmd_edition, "package_versions", lambda: {"aether-vault-lite": "1.15.0", "aether-vault": None, "aether-vault-driver": "1.0.0"})
    monkeypatch.setattr(editions, "describe", lambda: {"edition": "lite", "source": "test", "main_installed": False, "note": ""})
    cmd_maintenance._edition_checks(Path("."), {}, lines.append, lines.append)
    assert any("AV Driver 1.0.0 is installed" in line and "av driver enable" in line for line in lines)


def test_every_folder_with_code_is_part_of_the_distribution():
    """A listed package set that misses a folder ships a Driver that cannot import itself."""
    setuptools = pytest.importorskip("setuptools")
    tomllib = pytest.importorskip("tomllib")
    root = Path(__file__).resolve().parents[3] / "packaging" / "aether-vault-driver"
    find = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["setuptools"]["packages"]["find"]
    found = set(setuptools.find_packages(str(root), include=find["include"]))
    folders = {".".join(path.parent.relative_to(root).parts) for path in (root / "av_driver").rglob("*.py")}
    assert folders <= found, folders - found


def test_all_brings_the_driver_extras_on_both_editions():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    _install, extras = load_setup(MAIN).requirements("1.15.0")
    lite = project["optional-dependencies"]
    for name in ("driver-compute", "driver-container"):
        assert extras[name] == lite[name][1:]  # the same libraries; Main already requires the Driver
        assert set(extras[name]) <= set(extras["all"])
    assert {"torch>=2.0", "grpcio>=1.60"} <= set(extras["all"])
