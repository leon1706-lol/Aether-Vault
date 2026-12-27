"""Names a platform cannot show fail the mount with a list, or are shown under a changed name; nothing is merged or dropped."""
from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from av_driver.fs import naming


def test_a_posix_system_shows_everything_as_it_is():
    paths = ["CON", "A.txt", "a.txt", "x?y", "trail."]
    assert naming.plan(paths, "posix") == ({p: p for p in paths}, [])


def test_windows_renames_reserved_forbidden_and_clashing_names():
    shown, problems = naming.plan(["con.txt", "A.txt", "a.txt", "x?y", "trail.", "Dir/one", "dir/two", "nul", "ok/LPT1"], "windows")
    assert shown["A.txt"] == "A.txt" and shown["a.txt"] == "a (2).txt"
    assert shown["con.txt"] == "con_.txt" and shown["nul"] == "nul_" and shown["x?y"] == "x_y" and shown["trail."] == "trail_"
    assert shown["ok/LPT1"] == "ok/LPT1_" and shown["Dir/one"] == "Dir/one" and shown["dir/two"] == "dir (2)/two"
    assert any("differs only in case" in p for p in problems) and any("not a valid name" in p for p in problems)


def test_macos_treats_both_unicode_forms_as_one_name():
    composed, decomposed = "caf\u00e9", "cafe\u0301"
    shown, problems = naming.plan([composed, decomposed], "macos")
    assert len({naming._fold(v, "macos") for v in shown.values()}) == 2 and len(problems) == 1


NAME = st.text(alphabet="aAcCoOnN.? _(2)", min_size=1, max_size=5).filter(lambda n: n not in (".", ".."))
PATHS = st.lists(st.lists(NAME, min_size=1, max_size=3).map("/".join), max_size=12, unique=True)


@given(PATHS, st.sampled_from(["windows", "macos", "posix"]))
def test_every_path_keeps_its_own_place(paths, system):
    files = [p for p in paths if not any(other.startswith(p + "/") for other in paths)]
    shown, _ = naming.plan(files, system)
    assert set(shown) == set(files)
    folded = [tuple(naming._fold(part, system) for part in value.split("/")) for value in shown.values()]
    assert len(set(folded)) == len(files)
    assert not any(a != b and b[:len(a)] == a for a in folded for b in folded)  # no file sits where a folder is
    if system == "windows":
        for value in shown.values():
            assert all(naming._shown(part, system) == part for part in value.split("/"))
