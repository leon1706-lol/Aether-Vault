"""AV-01: remote tree paths never leave the repository, whichever command restores them."""
import hashlib
import json
import os
import re
from pathlib import Path

import pytest
from click.testing import CliRunner

from python.av_cli import core
from python.av_cli.exceptions import UnsafePathError
from python.av_cli.index import Index
from python.av_cli.main import cli
from python.av_cli.pathsafe import ensure_parent_dirs, safe_repo_path, validate_rel_path, validate_tree_paths

BAD = ["../outside.txt", "a/../../outside.txt", "/etc/passwd", "C:/Windows/x.txt", "C:x", "a\\b", "a//b", "a/./b", "",
       "trailing/", ".av/config", ".AV/objects/x", "nul\x00byte", "a/\n/b", "x" * 300,
       "/".join(["d"] * 65) + "/f"]


def _digest(data):
    return hashlib.sha256(data).hexdigest()


class Remote:
    def server_available(self):
        return False


def _put(root, data):
    h = _digest(data)
    p = root / ".av" / "objects" / h[:2] / h[2:]
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    return h


@pytest.fixture
def work(tmp_path):
    root = tmp_path / "repo"
    (root / ".av" / "objects").mkdir(parents=True)
    (tmp_path / "outside.txt").write_text("untouched")
    return root


def _outside_untouched(work):
    assert (work.parent / "outside.txt").read_text() == "untouched"
    assert sorted(p.name for p in work.parent.iterdir()) == ["outside.txt", "repo"]


@pytest.mark.parametrize("rel", BAD)
def test_validate_rel_path_rejects(rel):
    with pytest.raises(UnsafePathError):
        validate_rel_path(rel)


@pytest.mark.parametrize("rel", ["a", "dir/sub/file.bin", "weights-v1.2_final.safetensors", "ünï/cödé.py", ".gitignore", ".avignore"])
def test_validate_rel_path_accepts(rel):
    assert validate_rel_path(rel) == rel


@pytest.mark.parametrize("rel", ["CON", "dir/nul.txt", "ab:c", "x.", "x ", "a<b", "com1.log"])
def test_windows_rules_apply_when_requested(rel):
    with pytest.raises(UnsafePathError):
        validate_rel_path(rel, windows=True)
    assert validate_rel_path(rel, windows=False) == rel


def test_non_string_path_is_rejected():
    with pytest.raises(UnsafePathError):
        validate_rel_path(5)
    with pytest.raises(UnsafePathError):
        validate_tree_paths(["ok", None])


def test_checkout_rejects_parent_directory_traversal(work):
    h = _put(work, b"evil")
    with pytest.raises(UnsafePathError):
        core.materialize_file(work, Remote(), "../outside.txt", h)
    _outside_untouched(work)


@pytest.mark.parametrize("rel", ["/abs.txt", "C:/drive.txt", "..\\up.txt"])
def test_absolute_and_drive_paths_are_rejected_before_any_write(work, rel):
    h = _put(work, b"evil")
    idx = Index(work)
    tree = {"good.txt": {"hash": h, "size": 4, "type": "file"}, rel: {"hash": h, "size": 4, "type": "file"}}
    with pytest.raises(UnsafePathError):
        core._materialize_tree(work, Remote(), tree, idx)
    assert not (work / "good.txt").exists() and idx.entries == {}
    _outside_untouched(work)


def test_merge_validates_all_paths_before_mutating_worktree(work):
    h = _put(work, b"data")
    (work / "keep.txt").write_text("keep")
    idx = Index(work)
    idx.add_entry("keep.txt", _digest(b"keep"), 4, 0, "file", auto_save=True)
    tree = {"new.txt": {"hash": h, "size": 4, "type": "file"}, "x/../../outside.txt": {"hash": h, "size": 4, "type": "file"}}
    with pytest.raises(UnsafePathError):
        core._materialize_tree(work, Remote(), tree, idx)
    assert (work / "keep.txt").read_text() == "keep" and not (work / "new.txt").exists()
    assert list(idx.entries) == ["keep.txt"]
    _outside_untouched(work)


def test_legacy_code_artifact_tree_is_validated_too(work):
    h = _put(work, b"data")
    tree = {"code": {"../outside.txt": h}, "artifacts": {}}
    with pytest.raises(UnsafePathError):
        core._materialize_tree(work, Remote(), tree, Index(work))
    tree = {"code": {}, "artifacts": {"/abs.bin": {"hash": h, "size": 4}}}
    with pytest.raises(UnsafePathError):
        core._materialize_tree(work, Remote(), tree, Index(work))
    _outside_untouched(work)


def test_remove_file_and_pointer_never_deletes_outside(work):
    for rel in ["../outside.txt", "/etc/hosts", "a/../../outside.txt"]:
        with pytest.raises(UnsafePathError):
            core.remove_file_and_pointer(work, rel)
    _outside_untouched(work)


def test_old_index_entry_outside_the_repo_is_dropped_not_deleted(work):
    h = _put(work, b"data")
    idx = Index(work)
    idx.entries["../outside.txt"] = {"hash": h, "size": 4, "mtime_ns": 0, "type": "file", "staged": False}
    core._materialize_tree(work, Remote(), {"ok.txt": {"hash": h, "size": 4, "type": "file"}}, idx)
    assert (work / "ok.txt").read_bytes() == b"data"
    _outside_untouched(work)


def _symlink(link, target):
    try:
        os.symlink(target, link, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not permitted here")


def test_checkout_rejects_symlink_parent_escape(work):
    outside_dir = work.parent / "elsewhere"
    outside_dir.mkdir()
    _symlink(work / "link", outside_dir)
    h = _put(work, b"evil")
    with pytest.raises(UnsafePathError):
        core.materialize_file(work, Remote(), "link/pwned.txt", h)
    assert list(outside_dir.iterdir()) == []
    with pytest.raises(UnsafePathError):
        core.remove_file_and_pointer(work, "link/pwned.txt")


@pytest.mark.skipif(os.name != "nt", reason="junctions are a Windows feature")
def test_checkout_rejects_junction_parent_escape(work):
    import subprocess

    from _isolated_env import subprocess_env

    outside_dir = work.parent / "elsewhere"
    outside_dir.mkdir()
    made = subprocess.run(["cmd", "/c", "mklink", "/J", str(work / "junc"), str(outside_dir)], capture_output=True,
                          env=subprocess_env(work.parent))
    if made.returncode != 0:
        pytest.skip("cannot create a junction here")
    h = _put(work, b"evil")
    with pytest.raises(UnsafePathError):
        core.materialize_file(work, Remote(), "junc/pwned.txt", h)
    assert list(outside_dir.iterdir()) == []


def test_symlinked_target_file_is_not_written_through(work):
    victim = work.parent / "victim.txt"
    victim.write_text("original")
    try:
        os.symlink(victim, work / "f.txt")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not permitted here")
    h = _put(work, b"evil")
    with pytest.raises(UnsafePathError):
        core.materialize_file(work, Remote(), "f.txt", h)
    assert victim.read_text() == "original"


def test_safe_repo_path_and_ensure_parent_dirs(work):
    assert safe_repo_path(work, "a/b.txt") == work / "a" / "b.txt"
    dest = ensure_parent_dirs(work, "a/b/c.txt")
    assert dest == work / "a" / "b" / "c.txt" and dest.parent.is_dir()
    (work / "file").write_text("x")
    with pytest.raises(UnsafePathError):
        ensure_parent_dirs(work, "file/inner.txt")


def test_stash_apply_rejects_unsafe_path(repo):
    runner = CliRunner()
    (repo / "n.py").write_text("data")
    assert runner.invoke(cli, ["add", "n.py"]).exit_code == 0
    assert runner.invoke(cli, ["stash"]).exit_code == 0
    rec_file = next((repo / ".av" / "stash").iterdir())
    record = json.loads(rec_file.read_text())
    record["entries"].append({**record["entries"][0], "rel_path": "../outside.txt"})
    rec_file.write_text(json.dumps(record))
    outside = repo.parent / "outside.txt"
    outside.write_text("untouched")
    result = runner.invoke(cli, ["--output", "json", "stash", "apply"])
    assert result.exit_code != 0, result.output
    assert outside.read_text() == "untouched" and not (repo / "n.py").exists()


def test_checkout_of_a_crafted_commit_leaves_the_outside_alone(repo):
    runner = CliRunner()
    (repo / "a.txt").write_text("one")
    assert runner.invoke(cli, ["add", "a.txt"]).exit_code == 0
    assert runner.invoke(cli, ["commit", "-m", "first", "--no-upload"]).exit_code == 0
    commits = repo / ".av" / "commits"
    src = next(commits.iterdir())
    data = json.loads(src.read_text())
    evil = _put(repo, b"evil")
    data["tree"]["../outside.txt"] = {"hash": evil, "size": 4, "type": "file"}
    new_hash = "ab" * 32
    data["hash"] = new_hash
    (commits / f"{new_hash}.json").write_text(json.dumps(data))
    outside = repo.parent / "outside.txt"
    outside.write_text("untouched")
    result = runner.invoke(cli, ["--output", "json", "checkout", new_hash])
    assert result.exit_code != 0, result.output
    assert outside.read_text() == "untouched"


from hypothesis import given, settings, strategies as st


@settings(max_examples=400, deadline=None)
@given(st.text(max_size=120))
def test_accepted_paths_never_escape(rel):
    for windows in (False, True):
        try:
            clean = validate_rel_path(rel, windows=windows)
        except UnsafePathError:
            continue
        parts = clean.split("/")
        assert not clean.startswith("/") and ".." not in parts and "" not in parts and "." not in parts
        assert "\\" not in clean and not re.match(r"^[A-Za-z]:", clean) and parts[0].lower() != ".av"


# ---- boundaries of the shared rule (killed mutants) --------------------------------------------------------------------

from python.av_server.relpath import MAX_COMPONENT_LEN, MAX_DEPTH, MAX_PATH_LEN, rel_path_problem  # noqa: E402


def test_length_limits_are_inclusive_at_the_edge():
    assert rel_path_problem("a" * MAX_COMPONENT_LEN, windows=False) is None
    assert rel_path_problem("a" * (MAX_COMPONENT_LEN + 1), windows=False)
    assert rel_path_problem("é" * 127 + "a", windows=False) is None  # 255 bytes in 128 characters
    assert rel_path_problem("é" * 128, windows=False)  # 256 bytes in 128 characters
    deep = "/".join("d" for _ in range(MAX_DEPTH))
    assert rel_path_problem(deep, windows=False) is None
    assert rel_path_problem(deep + "/d", windows=False)
    # Sixteen 250-character components, then one sized so the whole path is exactly the limit.
    head = "/".join(["x" * 250] * 16)
    exact = head + "/" + "y" * (MAX_PATH_LEN - len(head) - 1)
    assert len(exact) == MAX_PATH_LEN and len(exact.rsplit("/", 1)[1]) <= MAX_COMPONENT_LEN
    assert rel_path_problem(exact, windows=False, max_depth=100) is None
    assert rel_path_problem(exact + "z", windows=False, max_depth=100) == f"longer than {MAX_PATH_LEN} characters"


@pytest.mark.parametrize("char,bad", [("\x1f", True), (" ", False), ("\x7f", True), ("~", False), ("\x00", True)])
def test_control_character_boundaries(char, bad):
    assert bool(rel_path_problem(f"a{char}b", windows=False)) is bad


def test_av_directory_is_matched_case_insensitively_only_at_the_root():
    assert rel_path_problem(".AV/x", windows=False) and rel_path_problem(".av", windows=False)
    assert rel_path_problem("sub/.av/x", windows=False) is None
    assert rel_path_problem(".avatar/x", windows=False) is None


@pytest.mark.parametrize("name", ["a.", "a ", "CON", "con.txt", "Lpt9", "a<b", "a:b", 'a"b', "a|b", "a?b", "a*b"])
def test_windows_rules_apply_only_when_asked(name):
    assert rel_path_problem(f"d/{name}", windows=True)
    assert rel_path_problem(f"d/{name}", windows=False) is None


def test_windows_allows_ordinary_names_that_only_look_like_reserved_ones():
    for name in ("console", "nullable", "com10", "lpt", "aux1", "prn.txt.bak"):
        assert (rel_path_problem(name, windows=True) is None) is (name != "prn.txt.bak")


@pytest.mark.parametrize("path,reason", [("/abs/x", "absolute or drive-qualified"), ("C:x", "absolute or drive-qualified"),
                                         ("z:/x", "absolute or drive-qualified"), ("a/../b", "empty, '.' or '..' component")])
def test_absolute_and_drive_paths_report_their_own_reason(path, reason):
    assert rel_path_problem(path, windows=False) == reason
    assert rel_path_problem("ab:c", windows=False) is None  # not a one-letter drive


def test_error_message_shortens_long_paths_but_not_short_ones():
    from python.av_cli.exceptions import UnsafePathError
    from python.av_cli.pathsafe import validate_rel_path

    with pytest.raises(UnsafePathError) as short:
        validate_rel_path("../" + "a" * 36, windows=False)
    assert "..." not in str(short.value)
    with pytest.raises(UnsafePathError) as long:
        validate_rel_path("../" + "a" * 60, windows=False)
    assert "..." in str(long.value) and "a" * 60 not in str(long.value)


def test_ensure_parent_dirs_creates_a_missing_root_for_a_top_level_file(tmp_path):
    from python.av_cli.pathsafe import ensure_parent_dirs

    dest = ensure_parent_dirs(tmp_path / "not" / "yet", "f.txt")
    assert dest.parent.is_dir() and dest.name == "f.txt"


def test_a_final_component_that_is_a_link_is_refused(tmp_path, monkeypatch):
    from python.av_cli import pathsafe

    (tmp_path / "f.txt").write_text("x")
    monkeypatch.setattr(pathsafe, "_is_link", lambda st: True)
    with pytest.raises(UnsafePathError, match="link"):
        pathsafe.safe_repo_path(tmp_path, "f.txt")
    assert pathsafe.safe_repo_path(tmp_path, "f.txt", follow_final=True).name == "f.txt"


def test_a_parent_that_resolves_outside_the_root_is_refused(tmp_path, monkeypatch):
    from python.av_cli import pathsafe

    real = pathsafe.os.path.realpath
    monkeypatch.setattr(pathsafe.os.path, "realpath", lambda p: str(tmp_path / "elsewhere") if "sub" in str(p) else real(p))
    (tmp_path / "root" / "sub").mkdir(parents=True)
    with pytest.raises(UnsafePathError, match="outside"):
        pathsafe.safe_repo_path(tmp_path / "root", "sub/f.txt")
