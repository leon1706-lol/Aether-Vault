"""Threat: a malformed path reaches the mount."""
from __future__ import annotations

import pytest

from av_driver.rules import names


@pytest.mark.parametrize("name", ["", ".", "..", "a/b", "a\0b"])
def test_a_component_that_is_not_a_name_is_never_looked_up(name):
    assert not names.good_name(name)
    assert names.lookup([("a",), ("d", "f")], ("d", name)) is None


def test_lookup_returns_only_the_trees_own_entries():
    tree = [("data", "a.bin")]
    assert names.lookup(tree, ("data", "a.bin")) == ("data", "a.bin")
    for parts in (("data",), ("data", "a.bin", "x"), ("..", "data", "a.bin"), ()):
        assert names.lookup(tree, parts) is None
