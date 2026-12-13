"""scripts/coverage_lines_gate.py: passes only when no line is missing."""
import importlib.util
import json
from pathlib import Path

SPEC = importlib.util.spec_from_file_location("coverage_lines_gate", Path(__file__).resolve().parent.parent / "scripts" / "coverage_lines_gate.py")
gate = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(gate)


def report(tmp_path, missing):
    path = tmp_path / "coverage.json"
    path.write_text(json.dumps({"files": {"python/a.py": {"missing_lines": missing}},
                                "totals": {"covered_lines": 9 - len(missing), "num_statements": 9}}))
    return str(path)


def test_gate_passes_with_nothing_missing(tmp_path, capsys):
    assert gate.main(["gate", report(tmp_path, [])]) == 0
    assert "0 missing" in capsys.readouterr().out


def test_gate_names_every_missing_line(tmp_path, capsys):
    assert gate.main(["gate", report(tmp_path, [3, 4])]) == 1
    assert "python/a.py: 3, 4" in capsys.readouterr().out


def test_gate_needs_a_report_argument(capsys):
    assert gate.main(["gate"]) == 2
