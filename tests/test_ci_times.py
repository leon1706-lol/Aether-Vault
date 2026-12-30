import importlib.util
import json
from typing import Any
from pathlib import Path

_spec: Any = importlib.util.spec_from_file_location("ci_times", Path(__file__).resolve().parent.parent / "scripts" / "ci_times.py")
ci_times = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ci_times)


def _job(name, start, end, conclusion="success", steps=()):
    at = "2026-01-01T00:{:02d}:00Z".format
    return {"name": name, "conclusion": conclusion, "started_at": at(start), "completed_at": at(end),
            "steps": [{"name": n, "started_at": at(a), "completed_at": at(b)} for n, a, b in steps]}


def test_summary_counts_overlap_setup_and_late_starters():
    jobs = [_job("a", 0, 10, steps=[("Set up job", 0, 2), ("Run tests", 2, 9), ("Post checkout", 9, 10)]),
            _job("b", 5, 20), _job("c", 10, 12), _job("skipped", 0, 0, "skipped")]
    s = ci_times.summarise(jobs)
    assert (s["jobs"], s["wall_min"], s["job_min"], s["setup_min"], s["most_at_once"]) == (3, 20, 27, 3, 2)
    assert s["last_starters"][0] == ("c", 10)
    assert ci_times.summarise([_job("x", 0, 0, "skipped")]) is None


def test_main_prints_the_table_and_the_median(monkeypatch, capsys):
    answers = {"1": "\n".join(json.dumps(j) for j in [_job("a", 0, 10)]) + "\n", "2": ""}

    def run(args, **_kw):
        run_id = args[3].split("/runs/")[1].split("/")[0]
        return type("Done", (), {"stdout": answers[run_id]})()

    monkeypatch.setattr(ci_times.subprocess, "run", run)
    ci_times.main(["1", "2"])
    out = capsys.readouterr().out
    assert "| 1 | 1 | 10 | 10 | 0 | 0% | 1 |" in out and "| 2 | 0 |" in out and "Median: wall 10 min" in out
    assert "1, last to start: a (0 min)" in out
