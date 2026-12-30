"""The Phase 86 ledger and its completeness gate (scripts/driver_ledger.py, scripts/driver_complete.py)."""
from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    import sys

    sys.path.insert(0, str(ROOT / "scripts"))
    spec.loader.exec_module(module)
    return module


ledger_mod = _load("driver_ledger")
complete = _load("driver_complete")

PLAN = """intro
## Phase 86 · V1.15.0: Test

### WP1 · Contract
- first bullet
  continued here
1. numbered step
- [ ] a checkbox item
- x
**Gate:** the contract passes

```
- inside a fence
```

| Spec | What |
|---|---|
| `One` | does a thing |

plain paragraph

### WP14 to WP17 text
- late bullet
### Nothing deferred
- a rule
### Odd heading
- stray
"""

CONCEPT = """## **4.1 Core**
- core item
| a | b |
| --- | --- |
| row one | row two |
```
- fenced
```
- x
#### no number here
- outside any section
## **9. Writable**
- overlay item
## **99. Unknown**
- nowhere
"""


def test_plan_rows_pick_bullets_steps_gates_and_table_rows():
    rows = ledger_mod.plan_rows(PLAN)
    texts = [r["text"] for r in rows]
    assert "first bullet continued here" in texts and "numbered step" in texts and "a checkbox item" in texts
    assert any(t.startswith("**Gate:**") for t in texts) and "inside a fence" not in " ".join(texts)
    assert any("`One`" in t for t in texts) and not any("Spec |" in t for t in texts)
    assert "x" not in texts  # too short to be a requirement
    by_text = {r["text"]: r["needs"] for r in rows}
    assert by_text["first bullet continued here"] == ["WP1"]
    assert by_text["late bullet"] == ["WP14", "WP15", "WP16", "WP17"]
    assert by_text["a rule"] == ["RULES"] and by_text["stray"] == ["WP17"]


def test_a_text_without_the_plan_has_no_rows():
    assert ledger_mod.plan_rows("nothing here") == []


@pytest.mark.parametrize("heading,expected", [
    ("### WP9, WP9B, WP9C", ["WP9", "WP9B", "WP9C"]), ("#### This PC, as found", ["ENV"]),
    ("### Architecture", ["ARCH"]), ("#### Shared files, errors, locks", ["ARCH"]),
    ("#### Owner decisions", ["OWNER"]), ("#### Package layout", ["ARCH"]), ("### Context", ["RULES"]),
    ("#### Rules for the executor", ["RULES"]), ("### Risks", ["WP17"]),
])
def test_headings_name_their_work_packages(heading, expected):
    assert ledger_mod._wps(heading) == expected


def test_concept_rows_follow_the_section_map():
    rows = ledger_mod.concept_rows(CONCEPT)
    by_text = {r["text"]: r["needs"] for r in rows}
    assert by_text["core item"] == ["WP3"] and by_text["overlay item"] == ["WP9"]
    assert "fenced" not in " ".join(by_text) and "nowhere" not in " ".join(by_text)
    assert any(t.startswith("| row one") for t in by_text)


def test_extras_rows_cover_all_sixteen_items():
    rows = ledger_mod.extras_rows()
    assert len(rows) == 16 and all(r["source"] == "extras" and r["needs"] for r in rows)


def _built():
    ledger = ledger_mod.build(PLAN, CONCEPT, None)
    ledger_mod.settle(ledger)
    return ledger


def test_building_again_keeps_progress_and_old_concept_rows():
    ledger = _built()
    assert {r["status"] for r in ledger["rows"]} == {"open"}
    assert ledger_mod.finish(ledger, "WP1", "gate green on this PC", []) == []
    again = ledger_mod.build(PLAN, None, ledger)
    assert [r["status"] for r in again["rows"] if r["needs"] == ["WP1"] and r["source"] == "plan"] == ["done"] * 5
    assert any(r["source"] == "concept" for r in again["rows"])


def test_a_duplicate_requirement_is_one_row():
    ledger = ledger_mod.build(PLAN + "- stray\n", None, None)
    assert [r["text"] for r in ledger["rows"]].count("stray") == 1


def test_finishing_needs_evidence_and_real_paths(tmp_path):
    ledger = _built()
    assert ledger_mod.finish(ledger, "WP1", "short", [], tmp_path) == ["evidence is too short to be a gate result"]
    assert ledger_mod.finish(ledger, "WP1", "gate green", ["tests/none"], tmp_path) == ["tests/none does not exist"]
    (tmp_path / "tests").mkdir()
    assert ledger_mod.finish(ledger, "WP1", "gate green", ["tests"], tmp_path) == []
    assert ledger["finished"]["WP1"]["paths"] == ["tests"]


def test_a_row_with_several_work_packages_waits_for_all_of_them():
    ledger = _built()
    ledger_mod.finish(ledger, "WP14", "gate green", [])
    assert any(r["status"] == "open" and r["needs"][0] == "WP14" for r in ledger["rows"])
    for wp in ("WP15", "WP16", "WP17"):
        ledger_mod.finish(ledger, wp, "gate green", [])
    assert {r["status"] for r in ledger["rows"] if r["needs"] == ["WP14", "WP15", "WP16", "WP17"]} == {"done"}


def test_architecture_and_rule_rows_close_with_the_last_package():
    ledger = _built()
    ledger_mod.finish(ledger, "WP1", "gate green", [])
    assert any(r["status"] == "open" for r in ledger["rows"] if r["needs"] == ["RULES"])
    ledger_mod.finish(ledger, "WP17", "all gates green", [])
    assert all(r["status"] == "done" for r in ledger["rows"] if r["needs"] == ["RULES"])


def test_only_the_named_outside_causes_may_block_a_row():
    ledger = _built()
    row = ledger["rows"][0]["id"]
    assert "cause must be one of" in ledger_mod.block(ledger, [row], "too hard", "x")[0]
    assert ledger_mod.block(ledger, ["nope"], "lawyer", "x") == ["unknown row nope"]
    assert ledger_mod.block(ledger, [row], "lawyer", " ") == ["a reason is required"]
    assert ledger_mod.block(ledger, [row], "lawyer", "waits for review") == []
    assert ledger["rows"][0]["status"] == "blocked"
    ledger_mod.settle(ledger)
    assert ledger["rows"][0]["status"] == "blocked"  # settling never unblocks it


def test_check_names_open_rows_bad_blocks_and_missing_paths(tmp_path):
    ledger = _built()
    ledger["rows"][0].update(status="blocked", cause="whim")
    ledger["finished"]["WP1"] = {"evidence": "gate green", "paths": ["gone"], "date": "x"}
    found = ledger_mod.check(ledger, tmp_path)
    assert found[0].startswith(f"{len(ledger['rows']) - 1} open rows") and "blocked without an allowed cause" in found[1]
    assert "WP1: gone is gone" in found
    for row in ledger["rows"]:
        row.update(status="done", cause="lawyer")
    ledger["finished"] = {}
    assert ledger_mod.check(ledger, tmp_path) == []


def test_status_counts_rows_per_package():
    text = ledger_mod.status(_built())
    assert "WP1" in text and "total" in text and "finished: -" in text


def test_the_command_line_round_trip(tmp_path, capsys):
    path = tmp_path / "ledger.json"
    plan = tmp_path / "plan.md"
    plan.write_text(PLAN, encoding="utf-8")
    concept = tmp_path / "concept.txt"
    concept.write_text(CONCEPT, encoding="utf-8")
    main = ledger_mod.main
    assert main(["--ledger", str(path), "status"]) == 2
    assert main(["--ledger", str(path), "build", "--plan", str(plan), "--concept", str(concept)]) == 0
    ids = [r["id"] for r in json.loads(path.read_text(encoding="utf-8"))["rows"]][:2]
    assert main(["--ledger", str(path), "check"]) == 1
    assert main(["--ledger", str(path), "finish", "WP1", "--evidence", "no", "--test", "nowhere"]) == 1
    assert main(["--ledger", str(path), "finish", "WP1", "--evidence", "gate green here"]) == 0
    assert main(["--ledger", str(path), "block", *ids, "--cause", "lawyer", "--reason", "waits"]) == 0
    assert main(["--ledger", str(path), "block", "zz", "--cause", "lawyer", "--reason", "waits"]) == 1
    assert main(["--ledger", str(path), "status"]) == 0
    out = capsys.readouterr().out
    assert "open rows" in out and "finished: WP1" in out
    for row in (rows := json.loads(path.read_text(encoding="utf-8")))["rows"]:
        row["status"] = "done"
    rows["finished"] = {}
    path.write_text(json.dumps(rows), encoding="utf-8")
    assert main(["--ledger", str(path), "check"]) == 0


def test_the_real_ledger_covers_the_plan_the_concept_and_the_extras():
    ledger = json.loads(ledger_mod.LEDGER.read_text(encoding="utf-8"))
    sources = {r["source"] for r in ledger["rows"]}
    assert sources == {"plan", "concept", "extras"} and len(ledger["rows"]) > 1000
    assert {r["status"] for r in ledger["rows"]} <= {"open", "done", "blocked"}
    assert len({r["id"] for r in ledger["rows"]}) == len(ledger["rows"])


# ---------------------------------------------------------------------------
# driver_complete
# ---------------------------------------------------------------------------

def test_unfinished_markers_are_found_in_driver_code_only(tmp_path):
    (tmp_path / "packaging" / "aether-vault-driver" / "av_driver").mkdir(parents=True)
    code = tmp_path / "packaging" / "aether-vault-driver" / "av_driver" / "x.py"
    code.write_text("def f():\n    raise NotImplementedError\n# TODO later\nok = 1\n", encoding="utf-8")
    (tmp_path / "packaging" / "aether-vault-driver" / "av_driver" / "notes.md").write_text("TODO", encoding="utf-8")
    (tmp_path / "python" / "av_sdk").mkdir(parents=True)
    (tmp_path / "python" / "av_sdk" / "storage.py").write_text("x = 1  # FIXME\n", encoding="utf-8")
    found = complete.unfinished_markers(tmp_path)
    assert len(found) == 3 and all(":" in f for f in found)
    assert complete.unfinished_markers(tmp_path / "empty") == []


def _git_repo(path: Path, files: dict[str, str]) -> None:
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    for name, text in files.items():
        (path / name).write_text(text, encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=path, check=True)


def test_the_private_part_of_the_plan_must_not_appear_in_tracked_files(tmp_path):
    word = complete.PRIVATE[0]
    _git_repo(tmp_path, {"a.md": f"see {word} here", "b.md": "clean"})
    assert complete.private_leaks(tmp_path) == [f"a.md: mentions {word}"]


def test_private_leaks_ignore_huge_files_and_a_missing_git(tmp_path, monkeypatch):
    (tmp_path / "big.bin").write_bytes(b"x" * 5_000_001)
    _git_repo(tmp_path, {})
    assert complete.private_leaks(tmp_path) == []

    def nogit(*a, **k):
        raise FileNotFoundError

    monkeypatch.setattr(complete.subprocess, "run", nogit)
    assert complete.private_leaks(tmp_path) == []


def test_problems_and_main(tmp_path, monkeypatch, capsys):
    assert complete.problems(tmp_path) == ["development/driver-ledger.json does not exist"]
    (tmp_path / "development").mkdir()
    ledger = ledger_mod.build(PLAN, None, None)
    (tmp_path / "development" / "driver-ledger.json").write_text(json.dumps(ledger), encoding="utf-8")
    assert "open rows" in complete.problems(tmp_path)[0]
    monkeypatch.setattr(complete, "problems", lambda: ["one problem"])
    assert complete.main() == 1 and "one problem" in capsys.readouterr().out
    monkeypatch.setattr(complete, "problems", lambda: [])
    assert complete.main() == 0 and "complete" in capsys.readouterr().out


def test_another_phase_can_be_checked_with_its_own_ledger(tmp_path, capsys):
    other = tmp_path / "other.json"
    assert complete.main(["--ledger", str(other)]) == 1 and "does not exist" in capsys.readouterr().out
    ledger = ledger_mod.build(PLAN, None, None)
    for row in ledger["rows"]:
        row["status"] = "done"
    other.write_text(json.dumps(ledger), encoding="utf-8")
    assert not any("open rows" in p for p in complete.problems(ledger_path=other))


def test_single_rows_close_with_evidence_and_stay_closed(tmp_path):
    ledger = _built()
    row = ledger["rows"][0]["id"]
    assert ledger_mod.prove(ledger, ["nope"], "tests pass", ["x"], tmp_path) == ["unknown row nope", "x does not exist"]
    assert ledger_mod.prove(ledger, [row], "tests pass", [], tmp_path) == ["a row needs evidence and a test or code path"]
    (tmp_path / "tests").mkdir()
    assert ledger_mod.prove(ledger, [row], "tests pass", ["tests"], tmp_path) == []
    ledger_mod.settle(ledger)
    assert ledger["rows"][0]["status"] == "done" and ledger["rows"][0]["evidence"] == "tests pass"
    (tmp_path / "tests").rmdir()
    assert f"{row}: tests is gone" in ledger_mod.check(ledger, tmp_path)
