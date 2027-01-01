"""AV-08 / AV-09: every restored piece is verified by default, and the destination is replaced atomically."""
import errno
import hashlib
import os
import subprocess
import sys
import textwrap
import tracemalloc
from pathlib import Path

import pytest

from python.av_cli import core
from _engine_patch import patch_engine  # noqa: E402


def digest(data):
    return hashlib.sha256(data).hexdigest()


class Remote:
    def __init__(self, objects=None):
        self.objects, self.asked = objects, []

    def server_available(self):
        return self.objects is not None

    def download_object(self, h, dest):
        self.asked.append(h)
        if h not in (self.objects or {}):
            return False
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        Path(dest).write_bytes(self.objects[h])
        return True


def put(root, data):
    h = digest(data)
    p = root / ".av" / "objects" / h[:2] / h[2:]
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    return h


def damage(root, h):
    (root / ".av" / "objects" / h[:2] / h[2:]).write_bytes(b"rotten")


@pytest.fixture
def root(tmp_path):
    (tmp_path / ".av" / "objects").mkdir(parents=True)
    return tmp_path


def pieces_for(root, kind, parts):
    out, offset = [], 0
    for part in parts:
        entry = {"hash": put(root, part), "size": len(part)}
        if kind == "chunks":
            entry["offset"] = offset
        out.append(entry)
        offset += len(part)
    return out


def leftovers(root):
    return sorted(p.name for p in root.iterdir() if p.name.startswith(".av-restore"))


PARTS = [b"aaaa" * 10, b"bbbb" * 10, b"cccc" * 10]


@pytest.mark.parametrize("kind", ["layers", "chunks"])
def test_corrupt_local_piece_rejected_with_default_verify_setting(root, kind):
    pieces = pieces_for(root, kind, PARTS)
    damage(root, pieces[1]["hash"])
    (root / "m.bin").write_bytes(b"previous good content")
    with pytest.raises(core.MissingObjectError, match="is corrupt"):
        core.materialize_file(root, Remote(), "m.bin", digest(b"".join(PARTS)), **{kind: pieces})
    assert (root / "m.bin").read_bytes() == b"previous good content" and leftovers(root) == []


def test_corrupt_local_layer_rejected_with_default_verify_setting(root):
    test_corrupt_local_piece_rejected_with_default_verify_setting(root, "layers")


def test_corrupt_local_chunk_rejected_with_default_verify_setting(root):
    test_corrupt_local_piece_rejected_with_default_verify_setting(root, "chunks")


@pytest.mark.parametrize("kind", ["layers", "chunks"])
def test_a_corrupt_local_piece_is_refetched_when_a_registry_is_reachable(root, kind):
    pieces = pieces_for(root, kind, PARTS)
    damage(root, pieces[0]["hash"])
    remote = Remote({pieces[0]["hash"]: PARTS[0]})
    core.materialize_file(root, remote, "m.bin", digest(b"".join(PARTS)), **{kind: pieces})
    assert (root / "m.bin").read_bytes() == b"".join(PARTS) and remote.asked == [pieces[0]["hash"]]


def test_remote_corrupt_chunk_rejected(root):
    pieces = pieces_for(root, "chunks", PARTS)
    gone = pieces[2]["hash"]
    (root / ".av" / "objects" / gone[:2] / gone[2:]).unlink()
    remote = Remote({gone: b"not what was promised"})
    with pytest.raises(core.MissingObjectError, match="is corrupt"):
        core.materialize_file(root, remote, "m.bin", digest(b"".join(PARTS)), chunks=pieces)
    assert not (root / "m.bin").exists() and leftovers(root) == []


def test_corrupt_whole_object_is_refetched_or_refused(root):
    h = put(root, b"payload")
    damage(root, h)
    with pytest.raises(core.MissingObjectError, match="is corrupt"):
        core.materialize_file(root, Remote(), "a.bin", h)
    core.materialize_file(root, Remote({h: b"payload"}), "a.bin", h)
    assert (root / "a.bin").read_bytes() == b"payload"


def test_layer_hash_mismatch_does_not_replace_destination(root):
    pieces = pieces_for(root, "layers", PARTS)
    (root / "m.bin").write_bytes(b"old")
    with pytest.raises(core.MissingObjectError, match="does not match its hash"):
        core.materialize_file(root, Remote(), "m.bin", digest(b"something else entirely"), layers=pieces)
    assert (root / "m.bin").read_bytes() == b"old" and leftovers(root) == []


def test_chunk_order_or_offset_tampering_rejected(root):
    pieces = pieces_for(root, "chunks", PARTS)
    whole = digest(b"".join(PARTS))
    swapped = [{**pieces[0], "offset": pieces[1]["offset"]}, {**pieces[1], "offset": pieces[0]["offset"]}, pieces[2]]
    with pytest.raises(core.MissingObjectError):
        core.materialize_file(root, Remote(), "m.bin", whole, chunks=swapped)
    gap = [pieces[0], {**pieces[1], "offset": 999}, pieces[2]]
    with pytest.raises(core.MissingObjectError):
        core.materialize_file(root, Remote(), "m.bin", whole, chunks=gap)
    assert not (root / "m.bin").exists() and leftovers(root) == []


def test_wrong_declared_size_is_rejected(root):
    pieces = pieces_for(root, "layers", PARTS)
    pieces[1]["size"] += 1
    with pytest.raises(core.MissingObjectError):
        core.materialize_file(root, Remote(), "m.bin", digest(b"".join(PARTS)), layers=pieces)


@pytest.mark.parametrize("err", [errno.ENOSPC, errno.EIO])
def test_restore_disk_full_or_oserror_preserves_existing_destination(root, monkeypatch, err):
    pieces = pieces_for(root, "layers", PARTS)
    (root / "m.bin").write_bytes(b"previous good content")
    real = core._stream_piece
    calls = []

    def boom(f_out, src, whole):
        calls.append(src)
        if len(calls) == 2:
            raise OSError(err, "write failed")
        return real(f_out, src, whole)

    patch_engine(monkeypatch, "_stream_piece", boom)
    patch_engine(monkeypatch, "_assemble_natively", lambda *args: False)  # the Python writer; C++: test_native_core
    with pytest.raises(OSError):
        core.materialize_file(root, Remote(), "m.bin", digest(b"".join(PARTS)), layers=pieces)
    assert (root / "m.bin").read_bytes() == b"previous good content" and leftovers(root) == []


def test_restore_process_interruption_leaves_no_partial_final_file(root):
    pieces = pieces_for(root, "layers", PARTS)
    (root / "m.bin").write_bytes(b"previous good content")
    script = textwrap.dedent(f"""
        import os, sys
        sys.path.insert(0, {str(Path(__file__).resolve().parents[1])!r})
        from pathlib import Path
        from python.av_cli import core
        from av_engine import objects
        real = objects._stream_piece
        n = []
        def die(f_out, src, whole):
            n.append(1)
            if len(n) == 2:
                os._exit(7)
            return real(f_out, src, whole)
        objects._stream_piece = die
        objects._assemble_natively = lambda *args: False
        class R:
            def server_available(self): return False
        core.materialize_file(Path({str(root)!r}), R(), "m.bin", {digest(b"".join(PARTS))!r}, layers={pieces!r})
    """)
    from _isolated_env import subprocess_env

    done = subprocess.run([sys.executable, "-c", script], capture_output=True, env=subprocess_env(root))
    assert done.returncode == 7, done.stderr
    assert (root / "m.bin").read_bytes() == b"previous good content"


def test_restore_atomically_replaces_existing_file(root, monkeypatch):
    pieces = pieces_for(root, "layers", PARTS)
    (root / "m.bin").write_bytes(b"old")
    seen = []
    real = os.replace
    monkeypatch.setattr(core.os, "replace", lambda a, b: (seen.append((Path(a).name, Path(b).name)), real(a, b))[1])
    patch_engine(monkeypatch, "_assemble_natively", lambda *args: False)
    core.materialize_file(root, Remote(), "m.bin", digest(b"".join(PARTS)), layers=pieces)
    assert (root / "m.bin").read_bytes() == b"".join(PARTS)
    assert seen and seen[-1][1] == "m.bin" and seen[-1][0].startswith(".av-restore-") and leftovers(root) == []


def test_restore_temp_file_cleaned_after_hash_failure(root):
    pieces = pieces_for(root, "chunks", PARTS)
    with pytest.raises(core.MissingObjectError):
        core.materialize_file(root, Remote(), "m.bin", "0" * 64, chunks=pieces)
    assert leftovers(root) == []


def test_large_file_verification_is_streaming(root):
    size = 8 * 1024 * 1024
    parts = [bytes([i]) * size for i in range(3)]
    pieces = pieces_for(root, "layers", parts)
    whole = hashlib.sha256()
    for part in parts:
        whole.update(part)
    del parts
    tracemalloc.start()
    try:
        core.materialize_file(root, Remote(), "big.bin", whole.hexdigest(), layers=pieces)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert (root / "big.bin").stat().st_size == 3 * size
    assert peak < 6 * 1024 * 1024, peak


def test_a_downloaded_object_that_does_not_hash_to_its_id_is_not_cached(tmp_path):
    from python.av_engine.exceptions import MissingObjectError

    src, dst = tmp_path / "src", tmp_path / "dst"
    src.write_bytes(b"damaged")
    with pytest.raises(MissingObjectError, match="damaged in transit"):
        core._copy_verified(src, dst, hashlib.sha256(b"intact").hexdigest())
    assert not dst.exists() and not list(tmp_path.glob(".av-restore-*"))
