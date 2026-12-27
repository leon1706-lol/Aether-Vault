"""Background processes must not open windows on the user's desktop."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DETACHED = re.compile(r"""creationflags.*0x0+8\b|["']DETACHED_PROCESS["']|subprocess\.DETACHED_PROCESS""")


def test_nothing_starts_a_process_with_detached_process():
    sources = [*(ROOT / "python").rglob("*.py"), *(ROOT / "packaging" / "aether-vault-driver" / "av_driver").rglob("*.py")]
    assert sources and [str(p.relative_to(ROOT)) for p in sources if DETACHED.search(p.read_text(encoding="utf-8"))] == []
