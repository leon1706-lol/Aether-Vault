"""history helpers: unreadable commits, branch/ref resolution and log line rendering."""
import pytest

from python.av_engine import history
from python.av_engine.refs import RevisionError


def make(tmp_path):
    (tmp_path / ".av" / "refs" / "heads").mkdir(parents=True)
    (tmp_path / ".av" / "commits").mkdir()
    return tmp_path


def test_unknown_and_ambiguous_commit_prefixes_read_as_absent(tmp_path):
    repo = make(tmp_path)
    assert history.load_commit_local(repo, "abc") is None
    for name in ("ab1", "ab2"):
        (repo / ".av" / "commits" / f"{name}.json").write_text("{}")
    assert history.load_commit_local(repo, "ab") is None


def test_start_hash_resolution(tmp_path, monkeypatch):
    repo = make(tmp_path)
    assert history.resolve_start_hash(repo, None) == (None, None)
    (repo / ".av" / "HEAD").write_text("ref: refs/heads/main")
    assert history.resolve_start_hash(repo, None) == (None, None)
    assert history.head_branch(repo) == "main"
    (repo / ".av" / "refs" / "heads" / "main").write_text("tip")
    assert history.resolve_start_hash(repo, None) == ("tip", None)
    assert history.resolve_start_hash(repo, "main") == ("tip", None)
    monkeypatch.setattr("python.av_engine.refs.resolve_rev", lambda root, rev: (_ for _ in ()).throw(RevisionError("nope")))
    assert history.resolve_start_hash(repo, "ghost")[1] == "No such branch 'ghost'."
    monkeypatch.setattr("python.av_engine.refs.resolve_rev", lambda root, rev: (_ for _ in ()).throw(RevisionError("many", reason="ambiguous_revision")))
    with pytest.raises(RevisionError):
        history.resolve_start_hash(repo, "ghost")
    monkeypatch.setattr("python.av_engine.refs.resolve_rev", lambda root, rev: "resolved")
    assert history.resolve_start_hash(repo, "v1") == ("resolved", None)


def test_head_branch_for_detached_or_missing_head(tmp_path):
    repo = make(tmp_path)
    assert history.head_branch(repo) is None
    (repo / ".av" / "HEAD").write_text("deadbeef")
    assert history.head_branch(repo) is None


def test_log_line_formatting():
    commit = {"hash": "a" * 40, "message": "m", "author": "me", "timestamp": "2026-01-02T03:04:05",
              "tags": ["t"], "metrics": {"a": 1, "b": 2, "c": 3, "d": 4}}
    assert history.format_log_line(commit, ["main"], True) == f"[{'a' * 7}] (HEAD, main) m"
    meta = history.format_meta_line(commit)
    assert "2026-01-02 03:04" in meta and "tags: t" in meta and "(+1 more)" in meta
    assert history.format_meta_line({"hash": "x", "author": "anonymous"}) is None
