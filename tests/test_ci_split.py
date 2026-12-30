import json

from scripts import ci_split


def test_assign_balances_and_spreads_unknown_keys():
    chosen = ci_split.assign(["a", "b", "c", "d", "new"], {"a": 10, "b": 6, "c": 4, "d": 3}, 2)
    assert chosen["a"] != chosen["b"] and set(chosen.values()) == {0, 1} and len(chosen) == 5
    assert ci_split.assign(["x", "y"], {}, 2) == {"x": 0, "y": 1}


def test_select_keeps_files_together_or_divides_tests():
    nodes = ["tests/a.py::one", "tests/a.py::two", "tests/b.py::three"]
    parts = [ci_split.select(nodes, {}, n, 2) for n in (1, 2)]
    assert sorted(parts[0] + parts[1]) == sorted(nodes) and ["tests/a.py::one", "tests/a.py::two"] in parts
    assert [len(ci_split.select(nodes, {}, n, 3, "test")) for n in (1, 2, 3)] == [1, 1, 1]


def test_durations_come_from_junit_modules(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text("", encoding="utf-8")
    report = tmp_path / "junit.xml"
    report.write_text('<testsuites><testsuite><testcase classname="tests.test_a.TestX" time="1.5"/><testcase classname="tests.test_a" time="2"/>'
                      '<testcase classname="gone.test_b" time="9"/></testsuite></testsuites>', encoding="utf-8")
    assert ci_split.durations_from_junit([report], tmp_path) == {"tests/test_a.py": 3.5}
    assert ci_split.read_durations(tmp_path / "none.json") == {}


def _record(folder, part, ran, collected=("x", "y"), group="g", parts=2):
    body = {"group": group, "part": part, "parts": parts, "collected": list(collected), "ran": list(ran)}
    (folder / f"ids-{group}-{part}.json").write_text(json.dumps(body), encoding="utf-8")


def test_check_finds_what_no_part_ran(tmp_path):
    assert ci_split.check(tmp_path)[0].startswith("no ids files")
    _record(tmp_path, 1, ["x"])
    assert ci_split.check(tmp_path) == ["g: part(s) [2] did not report"]
    _record(tmp_path, 2, ["y"])
    assert ci_split.check(tmp_path) == []
    _record(tmp_path, 2, ["x"], collected=["x", "y", "z"])
    found = ci_split.check(tmp_path)
    assert [p.split(":")[1].split()[0] for p in found] == ["the", "1", "1"]


def test_main_checks_and_updates(tmp_path, capsys):
    _record(tmp_path, 1, ["x", "y"], parts=1)
    assert ci_split.main(["check", str(tmp_path)]) == 0 and "exactly one part" in capsys.readouterr().out
    (tmp_path / "empty").mkdir()
    assert ci_split.main(["check", str(tmp_path / "empty")]) == 1 and "::error::" in capsys.readouterr().err
    report = tmp_path / "junit.xml"
    report.write_text('<testsuite><testcase classname="tests.test_ci_split" time="2"/></testsuite>', encoding="utf-8")
    assert ci_split.main(["update", str(report), "--out", str(tmp_path / "d.json")]) == 0
    assert ci_split.read_durations(tmp_path / "d.json") == {"tests/test_ci_split.py": 2.0}
