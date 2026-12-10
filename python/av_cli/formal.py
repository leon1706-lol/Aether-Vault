"""Differential cases computed by the Lean 4 models in formal/ (`av prove --regen-cases`): run a Python
function on a case's `input` and compare with its `expected` to check it still matches the verified model."""
from __future__ import annotations

import hashlib
import json
from fractions import Fraction
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]


def cases_dir() -> Path:
    return REPO_ROOT / "tests" / "formal_cases"


def targets() -> list[str]:
    return sorted(path.stem for path in cases_dir().glob("*.json"))


def load_cases(target: str) -> dict[str, Any]:
    return json.loads((cases_dir() / f"{target}.json").read_text(encoding="utf-8"))


def decode_rational(value) -> Fraction | None:
    """`{"num": n, "den": d}` -> Fraction; null -> None."""
    if value is None:
        return None
    return Fraction(int(value["num"]), int(value["den"]))


def to_float(value) -> float | None:
    fraction = decode_rational(value)
    return None if fraction is None else float(fraction)


def normalize(data: bytes) -> bytes:
    return data.replace(bytes([13, 10]), bytes([10]))


def spec_sha256(spec_root: Path, spec_files: list[str]) -> str:
    """sha256 over the spec files' bytes in listed order (CRLF normalised to LF)."""
    digest = hashlib.sha256()
    for name in spec_files:
        digest.update(normalize((spec_root / name).read_bytes()))
    return digest.hexdigest()


def lake_command() -> str | None:
    """`lake` from PATH, else `$AV_ELAN_HOME/bin/lake`. The elan install is kept out of PATH on purpose: it also
    provides a `lean` executable, which must not shadow the QuantConnect `lean` CLI."""
    import os
    import shutil

    found = shutil.which("lake")
    if found:
        return found
    home = os.environ.get("AV_ELAN_HOME")
    if home:
        for name in ("lake.exe", "lake"):
            candidate = Path(home) / "bin" / name
            if candidate.exists():
                return str(candidate)
    return None


def lake_env() -> dict[str, str]:
    """The process environment, with ELAN_HOME pointing at `$AV_ELAN_HOME` when that is set."""
    import os

    env = dict(os.environ)
    if os.environ.get("AV_ELAN_HOME"):
        env["ELAN_HOME"] = os.environ["AV_ELAN_HOME"]
    return env
