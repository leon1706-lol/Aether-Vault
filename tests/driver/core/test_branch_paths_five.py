"""Editable folders with a taken inode number or a stray file that stays, and write-back comparisons of renamed files."""
from __future__ import annotations

from types import SimpleNamespace

from av_driver.fs import writeback
from av_driver.fs.tree import ROOT
from tests.driver.filesystem.test_overlay import env, names_of  # noqa: F401  (fixture)


def test_a_taken_inode_number_is_skipped_and_discard_closes_quiet_handles(env, monkeypatch):  # noqa: F811
    make, _, _ = env
    host = make()
    host._path[len(host._path) + 1] = "taken"
    assert host._ino_for("another") not in (0, ROOT)
    handle = host.create(ROOT, "new")
    host.release(handle)
    opened = host.open(host.lookup(ROOT, "new"))
    host._quiet.add(opened)
    (host.files_dir / "424242").write_bytes(b"left")
    host.discard()
    assert "new" not in names_of(host)


def test_a_path_is_the_same_as_the_registrys_only_when_both_are_there_or_both_gone():
    writer = object.__new__(writeback.Writer)
    there = SimpleNamespace(hash="h")
    repository = SimpleNamespace(resolve=lambda tip: SimpleNamespace(files={"base": there}))
    writer.overlay = SimpleNamespace(view={"base": ("b", "old")}, snapshot=SimpleNamespace(files={"old": there}))
    assert writer._same(repository, "t", "base") is True
    assert writer._same(repository, "t", "gone") is True
    writer.overlay.view = {}
    assert writer._same(repository, "t", "base") is False
