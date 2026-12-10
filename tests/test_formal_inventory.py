"""Every top-level function outside cmd_*.py is classified in formal/inventory.json (spec or an honest exclusion)."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _script():
    spec = importlib.util.spec_from_file_location("formal_inventory", ROOT / "scripts" / "formal_inventory.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_inventory_is_complete_and_current():
    mod = _script()
    inventory = json.loads(mod.INVENTORY.read_text(encoding="utf-8"))
    assert mod.check(inventory) == []


def test_no_backlog_entries_and_every_spec_target_exists():
    mod = _script()
    values = [v for rows in json.loads(mod.INVENTORY.read_text(encoding="utf-8"))["modules"].values() for v in rows.values()]
    assert values and not any("backlog" in v for v in values)
    targets = {v.split(":", 1)[1] for v in values if v.startswith("spec:")}
    assert len(targets) >= 30 and all((mod.LEAN_DIR / f"{t}.lean").is_file() for t in targets)


def test_the_checker_flags_a_missing_and_a_stale_entry():
    mod = _script()
    inv = json.loads(mod.INVENTORY.read_text(encoding="utf-8"))
    module = next(iter(inv["modules"]))
    gone = next(iter(inv["modules"][module]))
    del inv["modules"][module][gone]
    inv["modules"][module]["not_a_function"] = "excluded:io"
    inv["modules"][module]["x"] = "backlog"
    problems = mod.check(inv)
    assert any(p.startswith("missing") for p in problems) and any(p.startswith("stale") for p in problems)
    assert any("no backlog" in p for p in problems)
