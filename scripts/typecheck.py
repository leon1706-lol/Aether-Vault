"""mypy --strict on the SDK and the pure decision modules. The module list is the contract: a new pure module is added here."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULES = [
    "python/av_sdk",
    "packaging/aether-vault-plugin-sdk/av_plugin_sdk",
    "python/av_integrations",
    "python/av_cli/policy_gate.py",
    "python/av_cli/freeze_gate.py",
    "python/av_core/review_gate.py",
    "python/av_engine/revparse.py",
    "python/av_engine/merge.py",
    "python/av_engine/semdiff.py",
    "python/av_core/refnames.py",
    "python/av_server/budget_rules.py",
    "python/av_server/authz.py",
]


def main() -> int:
    return subprocess.run([sys.executable, "-m", "mypy", *MODULES], cwd=ROOT).returncode


if __name__ == "__main__":
    raise SystemExit(main())
