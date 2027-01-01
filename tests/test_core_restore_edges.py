"""materialize_file / tree_missing_objects / resolve_head_tree edge paths: missing pieces, remote download, corrupt data."""
import hashlib
import json
from pathlib import Path

import click
import pytest

from python.av_cli import core
from _engine_patch import patch_engine  # noqa: E402


class Remote:
    def __init__(self, up, objects=None):
        self.up, self.objects, self.asked = up, objects or {}, []

    def server_available(self):
        return self.up

    def download_object(self, h, dest):
        self.asked.append(h)
        if h not in self.objects:
            return False
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        Path(dest).write_bytes(self.objects[h])
        return True


def digest(data):
    return hashlib.sha256(data).hexdigest()


def put(root, data):
    h = digest(data)
    p = root / ".av" / "objects" / h[:2] / h[2:]
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    return h


@pytest.fixture
def root(tmp_path):
    (tmp_path / ".av" / "objects").mkdir(parents=True)
    return tmp_path


@pytest.mark.parametrize("kind", ["layers", "chunks"])
def test_split_entries_download_missing_pieces_then_verify(root, kind):
    a, b = b"aaaa", b"bbbbbb"
    ha, hb = digest(a), digest(b)
    put(root, a)
    pieces = [{"hash": ha, "offset": 0}, {"hash": hb, "offset": 4}]
    remote = Remote(True, {hb: b})
    whole = digest(a + b)
    core.materialize_file(root, remote, "m.bin", whole, **{kind: pieces}, verify=True)
    assert (root / "m.bin").read_bytes() == a + b and remote.asked == [hb]
    assert core.tree_missing_objects(root, {"m.bin": {"hash": whole, kind: pieces}}) == []


@pytest.mark.parametrize("kind", ["layers", "chunks"])
def test_split_entry_missing_piece_aborts_and_removes_partial(root, kind):
    ha = put(root, b"aaaa")
    pieces = [{"hash": ha, "offset": 0}, {"hash": "f" * 64, "offset": 4}]
    with pytest.raises(click.ClickException, match="aborted to avoid a corrupt artifact"):
        core.materialize_file(root, Remote(False), "m.bin", "x" * 64, **{kind: pieces})
    assert not (root / "m.bin").exists()
    assert core.tree_missing_objects(root, {"m.bin": {"hash": "x", kind: pieces}}) == ["m.bin"]


def test_reassembled_hash_mismatch_is_removed(root):
    ha = put(root, b"aaaa")
    with pytest.raises(core.MissingObjectError, match="does not match its hash"):
        core.materialize_file(root, Remote(False), "m.bin", "0" * 64, layers=[{"hash": ha}], verify=True)
    assert not (root / "m.bin").exists()


def test_whole_object_paths(root):
    data = b"payload"
    h = put(root, data)
    core.materialize_file(root, Remote(False), "a.bin", h, verify=True)
    assert (root / "a.bin").read_bytes() == data
    bad = root / ".av" / "objects" / h[:2] / h[2:]
    bad.write_bytes(b"rot")
    (root / "a.bin").write_bytes(b"keep")
    with pytest.raises(core.MissingObjectError, match="is corrupt"):
        core.materialize_file(root, Remote(False), "a.bin", h, verify=True)
    assert (root / "a.bin").read_bytes() == b"keep"
    assert core.tree_missing_objects(root, {"a.bin": {"hash": h}}, verify=True) == ["a.bin"]
    assert core.tree_missing_objects(root, {"a.bin": {"hash": h}}) == []
    missing = digest(b"gone")
    with pytest.raises(core.MissingObjectError, match="is missing"):
        core.materialize_file(root, Remote(False), "b.bin", missing)
    with pytest.raises(core.MissingObjectError, match="is missing"):
        core.materialize_file(root, Remote(True), "b.bin", missing, quiet=True)
    fetched = Remote(True, {missing: b"gone"})
    core.materialize_file(root, fetched, "sub/b.bin", missing)
    assert (root / "sub" / "b.bin").read_bytes() == b"gone"
    assert (root / ".av" / "objects" / missing[:2] / missing[2:]).read_bytes() == b"gone"


def test_read_committed_to_temp(root, tmp_path_factory, monkeypatch):
    h = put(root, b"hello")
    temp = tmp_path_factory.mktemp("tmp")
    out = core.read_committed_to_temp(root, "x/h.txt", {"hash": h}, temp)
    assert out.read_bytes() == b"hello"
    missing = digest(b"nope")
    built = []

    class Client(Remote):
        def __init__(self, url, token):
            super().__init__(True, {missing: b"nope"})
            built.append((url, token))

    import python.av_engine.client as client_mod

    monkeypatch.setattr(client_mod, "VaultClient", Client)
    patch_engine(monkeypatch, "resolve_remote", lambda r: ("http://x", "t"))
    got = core.read_committed_to_temp(root, "n.txt", {"hash": missing}, temp)
    assert got.read_bytes() == b"nope" and built == [("http://x", "t")]


def test_remove_file_and_pointer_prunes_empty_parents(root):
    nested = root / "a" / "b"
    nested.mkdir(parents=True)
    (nested / "f.bin").write_text("x")
    (root / "a" / "keep.txt").write_text("k")
    core.remove_file_and_pointer(root, "a/b/f.bin")
    assert not nested.exists() and (root / "a" / "keep.txt").exists()
    core.remove_file_and_pointer(root, "a/missing.bin")
    (root / "ptr.av-pointer").write_text("p")
    core.remove_file_and_pointer(root, "ptr")
    assert not (root / "ptr.av-pointer").exists()


def test_resolve_head_tree_shapes(root):
    assert core.resolve_head_tree(root) == {}
    head = root / ".av" / "HEAD"
    head.write_text("ref: refs/heads/main")
    assert core.resolve_head_tree(root) == {}
    head.write_text("c" * 64)
    assert core.resolve_head_tree(root) == {}
    (root / ".av" / "commits").mkdir()
    legacy = {"tree": {"code": {"a.py": "h1"}, "artifacts": {"m.bin": {"hash": "h2", "size": 9, "layers": [{"hash": "l"}]}, "n.bin": {"hash": "h3", "size": 1}}}}
    (root / ".av" / "commits" / ("c" * 64 + ".json")).write_text(json.dumps(legacy))
    tree = core.resolve_head_tree(root)
    assert tree["a.py"]["type"] == "code" and tree["m.bin"]["layers"] == [{"hash": "l"}] and tree["n.bin"]["layers"] == []
    ref = root / ".av" / "refs" / "heads"
    ref.mkdir(parents=True)
    (ref / "main").write_text("d" * 64)
    head.write_text("ref: refs/heads/main")
    flat = {"tree": {"a.py": {"hash": "z", "size": 1}}}
    (root / ".av" / "commits" / ("d" * 64 + ".json")).write_text(json.dumps(flat))
    assert core.resolve_head_tree(root) == flat["tree"]
