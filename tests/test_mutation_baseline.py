"""development/mutation-baseline.json: every tolerated survivor is justified, the baseline only shrinks against git HEAD, and (when a
fresh report exists) the report has no survivor beyond the baseline. The report comes from scripts/mutation_check.py."""
import json
import os
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BASELINE_PATH = ROOT / "development" / "mutation-baseline.json"
BASELINE = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))


def _allowed(baseline) -> Counter:
    return Counter({(f, s["kind"]): s["count"] for f, v in baseline["files"].items() for s in v["survivors"]})


def _where_now(path: str) -> str:
    """A moved module left an alias behind (`scripts/move_module.py`): its tolerated survivors moved with it."""
    file = ROOT / path
    # A moved package leaves only its front behind, so a module inside it is looked up there.
    stub = file if file.is_file() else file.parent / "__init__.py"
    first = stub.read_text(encoding="utf-8").partition("\n")[0] if stub.is_file() else ""
    if not first.startswith('"""Moved to `'):
        return path
    moved = f"python/{first.split('`')[1].replace('.', '/')}"
    return f"{moved}.py" if file.is_file() else f"{moved}/{file.name}"


def _before_the_split(path: str, known: set[str]) -> str:
    """A module split into a folder: its parts share what the whole file tolerated."""
    whole = f"{path.rpartition('/')[0]}.py"
    return whole if whole in known else path


def test_a_split_module_shares_its_tolerated_survivors():
    assert _before_the_split("python/a/accounts/signup.py", {"python/a/accounts.py"}) == "python/a/accounts.py"
    assert _before_the_split("python/a/accounts/signup.py", {"python/a/other.py"}) == "python/a/accounts/signup.py"


def test_a_moved_module_keeps_its_tolerated_survivors():
    assert _where_now("python/av_cli/signing.py") == "python/av_core/signing.py"
    assert _where_now("python/av_core/signing.py") == "python/av_core/signing.py"
    assert _where_now("python/av_server/billing/service.py") == "python/av_areas/accounts/server/billing/service.py"


def test_every_tolerated_survivor_has_a_reason():
    for path, entry in BASELINE["files"].items():
        assert (ROOT / path).is_file(), path
        for s in entry["survivors"]:
            assert len(s["reason"]) > 20 and s["count"] > 0, (path, s)


def test_baseline_never_grows_against_head():
    try:
        out = subprocess.run(["git", "show", "HEAD:development/mutation-baseline.json"], cwd=ROOT, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        pytest.skip("git unavailable")
    if out.returncode != 0:
        pytest.skip("no committed baseline yet")
    head = Counter({(_where_now(f), kind): n for (f, kind), n in _allowed(json.loads(out.stdout)).items()})
    known = {f for f, _ in head}
    now = Counter()
    for (f, kind), n in _allowed(BASELINE).items():
        now[_before_the_split(f, known), kind] += n
    grown = {k: (head.get(k, 0), n) for k, n in now.items() if n > head.get(k, 0)}
    assert not grown, f"the tolerated-survivor baseline may only shrink: {grown}"


def test_fresh_report_has_no_survivor_beyond_the_baseline():
    report_path = Path(os.environ.get("AV_MUTATION_REPORT", ROOT / "mutation-report.json"))
    if not report_path.is_file():
        pytest.skip("no mutation report (run scripts/mutation_check.py --out mutation-report.json)")
    report = json.loads(report_path.read_text(encoding="utf-8"))
    allowed = _allowed(BASELINE)
    for f in report["files"]:
        assert f.get("error") is None, f"{f['file']}: {f['error']}"
        got = Counter(s["kind"] for s in f["survivors"])
        for kind, n in got.items():
            assert n <= allowed.get((f["file"], kind), 0), f"{f['file']}: {n} surviving {kind} mutant(s), baseline allows {allowed.get((f['file'], kind), 0)}"


def test_baseline_covers_exactly_the_mutation_targets():
    import importlib.util

    spec = importlib.util.spec_from_file_location("mutation_check", ROOT / "scripts" / "mutation_check.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["mutation_check"] = mod
    spec.loader.exec_module(mod)
    assert set(BASELINE["files"]) == set(mod.TARGETS)
