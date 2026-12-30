"""Every named point where the Driver can be made to stop has a test that stops it there."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
POINT = re.compile(r"""(?:faults\.point|AV_FAULT)\(\s*["']([a-z]+\.[a-z-]+)["']\s*\)""")


def named_in(files) -> set[str]:
    return {name for file in files for name in POINT.findall(file.read_text(encoding="utf-8"))}


def test_every_point_has_a_kill_test():
    package = ROOT / "packaging" / "aether-vault-driver"
    points = named_in([*(package / "av_driver").rglob("*.py"), *(package / "native" / "src").rglob("*.cpp"),
                       *(package / "native" / "src").rglob("*.h")])
    assert len(points) >= 29, sorted(points)
    tests = "".join(file.read_text(encoding="utf-8") for file in (ROOT / "tests" / "driver").rglob("test*kill*.py"))
    missing = sorted(name for name in points if f'"{name}"' not in tests)
    assert not missing, f"no kill test stops at: {missing}"
