"""The Lean specs must contain no `sorry`/`admit`/`axiom` declarations."""
from __future__ import annotations

import re
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent / "formal"
_BAD = re.compile(r"(?<![\w.])(sorry|admit|native_decide)(?![\w])|^\s*axiom\s", re.M)


def _strip_comments(text: str) -> str:
    text = re.sub(r"/-.*?-/", "", text, flags=re.S)
    return re.sub(r"--[^\n]*", "", text)


def test_specs_are_complete():
    files = sorted((_ROOT / "AetherVaultFormal").glob("*.lean")) + [_ROOT / "AetherVaultFormal.lean"]
    assert len(files) > 20
    offenders = [f.name for f in files if _BAD.search(_strip_comments(f.read_text(encoding="utf-8")))]
    assert offenders == []


def test_every_spec_is_imported_by_the_root_module():
    root = (_ROOT / "AetherVaultFormal.lean").read_text(encoding="utf-8")
    for f in (_ROOT / "AetherVaultFormal").glob("*.lean"):
        if f.stem not in ("GenCases", "GenDriverCases"):
            assert f"AetherVaultFormal.{f.stem}" in root, f.name
