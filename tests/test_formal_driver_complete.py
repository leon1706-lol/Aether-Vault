"""Every specification of AV Driver has theorems, enough generated cases and a test that compares them with the code."""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPECS = ROOT / "formal" / "AetherVaultFormal"
# Proofs about models of the whole system: tied to the code by replaying recorded steps (`av_driver.core.trace`), not by cases.
WHOLE = {"DriverEndToEnd", "DriverConcurrent", "DriverProgress", "DriverCrash", "DriverIsolation", "DriverFailClosed"}
SHARED = {"DriverBase"}


def driver_specs() -> list[Path]:
    return sorted(p for p in [*SPECS.glob("Driver*.lean"), SPECS / "ObjectCodec.lean", SPECS / "GgufLayout.lean"]
                  if p.stem not in SHARED)


def test_every_specification_states_a_theorem():
    without = [p.stem for p in driver_specs() if not re.search(r"^theorem ", p.read_text(encoding="utf-8"), re.M)]
    assert not without


def test_every_rule_specification_has_cases_and_a_comparison():
    generators = "".join(p.read_text(encoding="utf-8") for p in SPECS.glob("Gen*.lean"))
    comparisons = "".join(p.read_text(encoding="utf-8") for p in (ROOT / "tests").glob("test_formal_differential*.py"))
    problems = []
    for spec in driver_specs():
        if spec.stem in WHOLE:
            continue
        names = re.findall(rf'file "([a-z_0-9]+)" \["AetherVaultFormal/{spec.stem}\.lean"', generators)
        if not names:
            problems.append(f"{spec.stem}: no generated cases")
        for name in names:
            count = len(json.loads((ROOT / "tests" / "formal_cases" / f"{name}.json").read_text(encoding="utf-8"))["cases"])
            if count < 2000:
                problems.append(f"{spec.stem}: {name} has {count} cases, at least 2000 are required")
            if f'"{name}"' not in comparisons:
                problems.append(f"{spec.stem}: nothing compares {name} with the code")
    assert not problems, "\n".join(problems)


def test_every_specification_shows_its_assumptions_can_be_met():
    without = [p.stem for p in driver_specs() if not re.search(r"^example\b", p.read_text(encoding="utf-8"), re.M)]
    assert not without
