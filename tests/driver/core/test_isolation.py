"""AV Driver stays out of the way: ordinary `av` runs never load it, and it reaches the repository only through the contract."""
from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

from _isolated_env import subprocess_env

ROOT = Path(__file__).resolve().parents[3]
PACKAGE = ROOT / "packaging" / "aether-vault-driver" / "av_driver"
ALLOWED = {"av_sdk.storage", "av_sdk"}  # the contract (and the package it lives in)


def imported_modules(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            yield node.module


def test_the_driver_imports_only_the_storage_contract_from_the_rest_of_aether_vault():
    offenders = []
    for path in sorted(PACKAGE.rglob("*.py")):
        for module in imported_modules(path):
            top = module.split(".")[0]
            if top in ("av_core", "av_engine", "av_cli", "av_server", "av_plugins", "aether_core"):
                offenders.append(f"{path.relative_to(PACKAGE)}: {module}")
            elif top == "av_sdk" and module not in ALLOWED:
                offenders.append(f"{path.relative_to(PACKAGE)}: {module}")
    assert offenders == []


def test_ordinary_av_commands_never_import_the_driver_package(tmp_path):
    code = ("import sys\nimport av_cli.main as m\nfrom click.testing import CliRunner\n"
            "for args in (['--version'], ['--help'], ['capabilities'], ['edition']):\n    CliRunner().invoke(m.cli, args)\n"
            "print(sorted(x for x in sys.modules if x == 'av_driver' or x.startswith('av_driver.')))")
    # outside the checkout, whose own .av names the developer's registry
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=tmp_path,
                            env=subprocess_env(tmp_path / "home"), check=False)
    assert result.stdout.strip().splitlines()[-1] == "[]", result.stdout + result.stderr


def test_status_and_help_for_driver_start_nothing_and_import_no_runtime_pieces():
    code = ("import sys\nimport av_cli.main as m\nfrom click.testing import CliRunner\n"
            "CliRunner().invoke(m.cli, ['driver', '--help'])\n"
            "print(sorted(x for x in sys.modules if x.startswith('av_driver.')))")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=ROOT, check=False)
    assert result.stdout.strip().splitlines()[-1] == "[]", result.stdout + result.stderr


def test_the_dead_registry_patch_of_these_tests_does_not_outlive_them(tmp_path):
    # a fresh interpreter: the fault needs the command modules not to be imported yet
    code = ("import sys\nsys.path[:0] = ['tests/driver', '.']\n"
            "import pytest\nimport conftest\nmp = pytest.MonkeyPatch()\n"
            "conftest.no_real_registry.__wrapped__(mp)\nmp.undo()\n"
            "import python.av_cli.cmd_repo as repo, python.av_cli.cmd_sync as sync, python.av_cli.core as core\n"
            "print(repo._init_repo_structure is core._init_repo_structure is sync._init_repo_structure)")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=ROOT,
                            env=subprocess_env(tmp_path / "home"), check=False)
    assert result.stdout.strip().splitlines()[-1] == "True", result.stdout + result.stderr
