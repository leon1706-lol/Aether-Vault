"""AV-19: whatever the registry's path and tree validators accept stays inside the repository; nothing makes them raise."""
import os
import posixpath
import sys
from pathlib import Path

from hypothesis import given, settings, strategies as st

from av_server.relpath import rel_path_problem

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_server import server_module  # noqa: E402,F401

PIECES = st.sampled_from(["a", "b", ".", "..", "/", "//", "\\", "C:", ".av", ".AV", "é", "\n", "\x7f", " ", "x.bin"])
PATHS = st.lists(PIECES, max_size=12).map("".join) | st.text(max_size=40)


@settings(max_examples=400, deadline=None)
@given(PATHS)
def test_an_accepted_path_resolves_inside_its_root(path):
    if rel_path_problem(path, windows=False) is not None:
        return
    root = "/repo"
    joined = posixpath.normpath(posixpath.join(root, path))
    assert joined.startswith(root + "/") and ".." not in path.split("/") and not path.startswith("/")
    assert not os.path.isabs(path) and "\\" not in path and path.split("/")[0].lower() != ".av"


JSON = st.recursive(
    st.none() | st.booleans() | st.integers() | st.text(max_size=20),
    lambda children: st.lists(children, max_size=4) | st.dictionaries(st.text(max_size=12), children, max_size=4),
    max_leaves=12)
ENTRY = st.fixed_dictionaries({"hash": st.text(alphabet="0123456789abcdef", min_size=64, max_size=64)},
                              optional={"size": JSON, "type": JSON, "layers": JSON, "chunks": JSON})


@settings(max_examples=300, deadline=None)
@given(JSON | st.dictionaries(PATHS, JSON | ENTRY, max_size=6))
def test_tree_problem_never_raises_and_accepts_only_safe_paths(tree):
    why = server_module.tree_problem(tree)
    assert why is None or isinstance(why, str)
    if why is None:
        assert all(rel_path_problem(path, windows=False) is None for path in tree)
