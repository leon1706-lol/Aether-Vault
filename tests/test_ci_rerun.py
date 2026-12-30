import json

import pytest

from scripts import ci_rerun

RUN = {"run_attempt": 1, "conclusion": "failure", "head_sha": "abc", "head_branch": "master"}


@pytest.mark.parametrize("change,head,reason", [
    ({}, "abc", ""), ({"conclusion": "cancelled"}, "abc", ""), ({"run_attempt": 2}, "abc", "already run again once"),
    ({"conclusion": "success"}, "abc", "nothing failed"), ({}, "def", "the branch or tag has moved on"),
])
def test_only_a_first_attempt_of_the_current_commit_is_touched(change, head, reason):
    assert ci_rerun.reason_to_leave({**RUN, **change}, head) == reason


def fake_github(monkeypatch, jobs, notes, run=RUN):
    posted = []

    def gh(*args):
        if args[0] == "-X":
            posted.append(args[-1])
            return None
        path = args[0]
        if path.endswith("/annotations"):
            return [{"message": m} for m in notes.get(int(path.split("/")[-2]), [])]
        if "/jobs?" in path:
            page = int(path.rsplit("=", 1)[1])
            return {"jobs": jobs[(page - 1) * 30:page * 30]}
        return {"sha": "abc"} if "/commits/" in path else run

    monkeypatch.setattr(ci_rerun, "gh", gh)
    return posted


def job(number, conclusion):
    return {"id": number, "name": f"job {number}", "conclusion": conclusion}


def test_a_job_without_a_machine_is_run_again(monkeypatch, capsys):
    jobs = [job(n, "success") for n in range(31)] + [job(99, "cancelled")]
    posted = fake_github(monkeypatch, jobs, {99: ["The job was not acquired by Runner of type hosted"]})
    assert ci_rerun.main(["o/r", "7"]) == 0
    assert posted == ["repos/o/r/actions/runs/7/rerun-failed-jobs"] and "job 99" in capsys.readouterr().out


def test_an_ordinary_failure_and_an_old_commit_are_left_alone(monkeypatch, capsys):
    posted = fake_github(monkeypatch, [job(1, "failure")], {1: ["Process completed with exit code 1."]})
    assert ci_rerun.main(["o/r", "7"]) == 0 and "had a machine" in capsys.readouterr().out
    posted += fake_github(monkeypatch, [], {}, {**RUN, "head_sha": "old"})
    ci_rerun.main(["o/r", "7"])
    assert posted == [] and "moved on" in capsys.readouterr().out


def test_github_answers_are_read_as_json(monkeypatch):
    answers = iter([json.dumps({"a": 1}), "\n"])
    asked = []
    monkeypatch.setattr(ci_rerun.subprocess, "run", lambda args, **kw: asked.append(args) or type("R", (), {"stdout": next(answers)})())
    assert ci_rerun.gh("x") == {"a": 1} and ci_rerun.gh("-X", "POST", "y") is None
    assert asked[0] == ["gh", "api", "x"]


def test_the_command_line_takes_the_repository_and_the_run(monkeypatch, capsys):
    fake_github(monkeypatch, [], {}, {**RUN, "conclusion": "success"})
    monkeypatch.setattr(ci_rerun.sys, "argv", ["ci_rerun.py", "o/r", "7"])
    assert ci_rerun.main() == 0 and "nothing failed" in capsys.readouterr().out
