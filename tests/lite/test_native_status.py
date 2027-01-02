"""Native `av status` prints exactly what Python's does, or hands the command over."""
from __future__ import annotations

import json
import os
import shutil
import time

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from .test_native_remote import env, took_native, pytestmark, run  # noqa: F401 - env is a fixture


def same_as_python(env, repo, *, native=True):
    for flags in ((), ("--output", "json")):
        out, trace = run(env, repo, *flags, "status")
        expected, _ = run(env, repo, *flags, "status", native=False)
        assert out == expected
        assert took_native(trace, "status") is native, trace
    return out


def write(root, path, text="x"):
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


@pytest.fixture
def repo(env, tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (tmp_path / "home").mkdir(exist_ok=True)
    run(env, root, "init", "--yes")
    return root


def test_every_section(env, repo):
    same_as_python(env, repo)
    for name in ("kept.txt", "changed.txt", "gone.txt", "removed.txt", "d/deep.txt"):
        write(repo, name)
    run(env, repo, "add", ".")
    same_as_python(env, repo)
    run(env, repo, "commit", "-m", "base")
    assert "working tree clean" in run(env, repo, "status")[0]
    same_as_python(env, repo)
    write(repo, "changed.txt", "longer now")
    (repo / "gone.txt").unlink()
    write(repo, "staged.txt")
    run(env, repo, "add", "staged.txt")
    run(env, repo, "rm", "removed.txt")
    write(repo, "new/untracked.txt")
    for skipped in ("venv/x", "__pycache__/x.pyc", "a.pyc", "a.av-pointer", ".git/x"):
        write(repo, skipped)
    same_as_python(env, repo)
    assert "venv/x" in same_as_python({**env, "AV_NO_DEFAULT_IGNORES": " Yes "}, repo)
    write(repo, "staged.txt", "edited after add")  # listed as staged and as modified
    assert same_as_python(env, repo).count("staged.txt") == 2
    out, trace = run(env, repo / "new", "status")
    assert took_native(trace, "status") and "untracked.txt" in out


NAMES = st.sampled_from(["a", "b", "A.log", "ml", "out", "x.pkl", "keep.log", "deep"])
PATHS = st.lists(NAMES, min_size=1, max_size=3).map("/".join)
PATTERNS = st.lists(st.sampled_from([
    "*.log", "!keep.log", "out/", "/a", "ml/*.pkl", "**/deep", "deep/**", "a/**/b", "  ", "# c", "?", "A*", "x.pkl ",
    "!a", "/out/", "ml/", "*", "!*.pkl", "a//b", "/", "!", "b/", "deep/**/x.pkl",
]), max_size=6)


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(st.lists(PATHS, max_size=8), PATTERNS, PATTERNS)
def test_random_trees_and_ignore_rules(env, repo, paths, gitignore, avignore):
    for child in repo.iterdir():
        if child.name != ".av":
            shutil.rmtree(child) if child.is_dir() else child.unlink()
    for path in paths:
        try:
            write(repo, path)
        except OSError:  # a file where a folder is needed, or the reverse
            continue
    (repo / ".gitignore").write_text("\n".join(gitignore), encoding="utf-8")
    (repo / ".avignore").write_text("\n".join(avignore), encoding="utf-8")
    same_as_python(env, repo)


@pytest.mark.parametrize("damage", [
    lambda r: write(r, ".gitignore", "[ab].txt\n"),
    lambda r: write(r, ".avignore", "a\\#b\n"),
    lambda r: write(r, ".gitignore", "ä\n"),
    lambda r: (write(r, ".gitignore", "a\n"), write(r, "ümlaut")),
    lambda r: write(r, ".gitignore", "a\rb\n"),
    lambda r: write(r, ".av/pending_push", "{}"),
    lambda r: write(r, ".av/journal", "torn"),
    lambda r: write(r, ".av/last_conflict.json", "{}"),
    lambda r: write(r, ".av/config", json.dumps({"format": 9})),
    lambda r: (r / ".av" / "config").unlink(),
    lambda r: write(r, ".av/index", "not json"),
], ids=["bracket", "escape", "non-ascii-rule", "non-ascii-name", "carriage-return", "queue", "journal", "conflict", "format",
        "no-config", "index"])
def test_what_python_has_to_read(env, repo, damage):
    damage(repo)
    done_native = run(env, repo, "status", code=None)
    done_python = run(env, repo, "status", native=False, code=None)
    assert done_native[0] == done_python[0] and not took_native(done_native[1], "status")


def test_a_touched_file_is_left_to_python(env, repo):
    write(repo, "only.txt")
    run(env, repo, "add", ".")
    run(env, repo, "commit", "-m", "base")
    os.utime(repo / "only.txt", (1, 1))
    out, trace = run(env, repo, "status")
    assert not took_native(trace, "status") and "working tree clean" in out


def test_a_staged_removal_alone_is_not_clean(env, repo):
    write(repo, "only.txt")
    run(env, repo, "add", ".")
    run(env, repo, "commit", "-m", "base")
    run(env, repo, "rm", "only.txt")
    assert "working tree clean" not in same_as_python(env, repo)


def test_bom_and_options_and_a_detached_head(env, repo):
    (repo / ".gitignore").write_bytes(b"\xef\xbb\xbf*.log\r\n")
    write(repo, "a.log")
    same_as_python(env, repo)
    (repo / ".av" / "HEAD").write_text("0" * 64)
    assert '"branch": "detached"' in same_as_python(env, repo)
    _, trace = run(env, repo, "status", "--help")
    assert not took_native(trace, "status")


@pytest.mark.skipif(os.name == "nt", reason="creating links needs privileges on Windows")
def test_links_go_to_python(env, repo):
    write(repo, "real")
    (repo / "link").symlink_to(repo / "real")
    out, trace = run(env, repo, "status")
    assert not took_native(trace, "status") and "link" in out


def test_who_answers_status_when_no_daemon_runs(env, repo):
    """Lite, or a daemon that was opted out: native. AV Main: Python, which starts the daemon."""
    base = {k: v for k, v in env.items() if k not in ("AV_NO_DAEMON", "AV_DAEMON")}
    assert took_native(run(base, repo, "status")[1], "status")
    assert took_native(run({**base, "AV_CLIENT_EDITION": "main", "AV_DAEMON": "0"}, repo, "status")[1], "status")
    config = repo / ".av" / "config"
    original = config.read_text()
    config.write_text(json.dumps({**json.loads(original), "daemon": {"enabled": False}}))
    assert took_native(run({**base, "AV_CLIENT_EDITION": "main"}, repo, "status")[1], "status")


def test_a_double_star_in_the_middle(env, repo):
    for path in ("a/b", "a/m/n/b", "a/keep", "z/a/b"):
        write(repo, path)
    write(repo, ".gitignore", "a/**/b\n")
    out = same_as_python(env, repo)
    assert "a/keep" in out and "z/a/b" in out and '"a/m/n/b"' not in out


@pytest.mark.parametrize("setting, native", [("lite", True), ("main", False)])
def test_the_edition_setting_decides_who_answers(env, repo, tmp_path, setting, native):
    base = {k: v for k, v in env.items() if k not in ("AV_NO_DAEMON", "AV_DAEMON", "AV_CLIENT_EDITION")}
    write(tmp_path / "home", ".aether-vault/config.json", json.dumps({"edition": setting}))
    try:
        assert took_native(run(base, repo, "status")[1], "status") is native
    finally:
        stop_daemon(base, repo, started=not native)


def stop_daemon(env, repo, *, started):
    """The daemon starts in the background: wait for one that is on its way, so that none outlives the test."""
    for _ in range(150 if started else 1):
        if '"was_running":true' in run(env, repo, "--output", "json", "daemon", "stop", code=None)[0].replace(" ", ""):
            return
        time.sleep(0.2)
