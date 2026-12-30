import pytest

from av_integrations.core import limits
from av_plugin_sdk.errors import Damaged


def test_unsafe_paths_are_refused_and_platform_trouble_is_only_reported():
    found = limits.check_paths(["ok/a", "../up", "/abs", "a/" * 70 + "f", "aux.txt", "Dir/x", "dir/y"])
    refused = {p.path for p in found if p.refused}
    assert {"../up", "/abs", "a/" * 70 + "f"} <= refused
    warned = {p.path: p.reason for p in found if not p.refused}
    assert "not possible on Windows" in warned["aux.txt"] and "only in upper and lower case" in warned["dir/y"]
    assert "ok/a" not in refused | set(warned)


def test_totals_are_bounded():
    with pytest.raises(Damaged):
        limits.check_paths(["a", "b"], limits.Limits(files=1))
    budget = limits.Budget(limits.Limits(total_bytes=10))
    budget.add(10)
    for wrong in (1, -1):
        with pytest.raises(Damaged):
            budget.add(wrong)
    budget.unpacked(10, 100)
    budget.unpacked(1 << 20, 1 << 24)
    with pytest.raises(Damaged):
        budget.unpacked(100, 2 * 1024 * 1024)


def test_json_is_bounded_in_size_and_depth():
    assert limits.load_json(b'\xef\xbb\xbf{"a": "[[[[\\"{"}', limits.Limits(json_depth=1)) == {"a": '[[[["{'}
    assert limits.load_json("[1]") == [1]
    for data, bound in [(b"[[1]]", limits.Limits(json_depth=1)), (b"[1]", limits.Limits(json_bytes=1)),
                        (b"{", limits.DEFAULT), (b"\xff", limits.DEFAULT)]:
        with pytest.raises(Damaged):
            limits.load_json(data, bound)


def test_metadata_that_does_not_fit_is_handed_back_whole():
    kept, rest = limits.fit_metadata({"a": "x", "b": "y" * 100, "c": 1}, limits.Limits(metadata_bytes=30))
    assert kept == {"a": "x", "c": 1} and rest == {"b": "y" * 100}


def test_the_depth_limit_is_its_own_rule():
    [problem] = limits.check_paths(["a/b/c"], limits.Limits(depth=2))
    assert problem.refused and "deeper than 2" in problem.reason
