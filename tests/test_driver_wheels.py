"""The release builds AV Lite's and the Driver's wheels for the same interpreters and platforms."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def selection(path: str) -> list[str]:
    text = (ROOT / path).read_text(encoding="utf-8")
    table = text.split("[tool.cibuildwheel]", 1)[1].split("\n[", 1)[0]
    return re.findall(r"^(?:build|skip) = .*$", table, re.MULTILINE)


def test_the_driver_is_built_for_what_lite_is_built_for():
    lite = selection("pyproject.toml")
    assert len(lite) == 2 and selection("packaging/aether-vault-driver/pyproject.toml") == lite
