"""Phase 80 performance paths: inline publish, pointer check, daemon warm-up, lazy prompts."""
import hashlib
import sys


from python.av_engine import pointer
from python.av_engine import daemon_client
from python.av_cli import core, daemon, ui
from _engine_patch import patch_engine  # noqa: E402


def _obj(repo, digest):
    return repo / ".av" / "objects" / digest[:2] / digest[2:]


def test_publish_inline_stores_small_file_once(tmp_path):
    (tmp_path / ".av" / "objects").mkdir(parents=True)
    f = tmp_path / "a.bin"
    f.write_bytes(b"hello")
    digest = core._publish_inline(tmp_path, f)
    assert digest == hashlib.sha256(b"hello").hexdigest()
    stored = _obj(tmp_path, digest)
    assert stored.read_bytes() == b"hello"
    mtime = stored.stat().st_mtime_ns
    assert core._publish_inline(tmp_path, f) == digest
    assert stored.stat().st_mtime_ns == mtime  # duplicate content is not rewritten


def test_publish_inline_defers_large_files(tmp_path, monkeypatch):
    (tmp_path / ".av" / "objects").mkdir(parents=True)
    patch_engine(monkeypatch, "_INLINE_PUBLISH_MAX_BYTES", 4)
    f = tmp_path / "big.bin"
    f.write_bytes(b"12345")
    assert core._publish_inline(tmp_path, f) is None
    f.write_bytes(b"1234")  # exactly at the boundary is inline
    assert core._publish_inline(tmp_path, f) == hashlib.sha256(b"1234").hexdigest()


def test_hash_and_publish_whole_file_uses_inline_result(tmp_path):
    (tmp_path / ".av" / "objects").mkdir(parents=True)
    f = tmp_path / "a.txt"
    f.write_bytes(b"data")
    digest = core.hash_and_publish_whole_file(tmp_path, f)
    assert _obj(tmp_path, digest).read_bytes() == b"data"


def test_is_pointer_file_checks_magic_size_and_kind(tmp_path):
    magic = pointer._POINTER_MAGIC
    real = tmp_path / "p.av-pointer"
    real.write_bytes(magic + b"rest")
    assert pointer.is_pointer_file(real)
    short = tmp_path / "short"
    short.write_bytes(magic[:-1])
    assert not pointer.is_pointer_file(short)
    other = tmp_path / "other"
    other.write_bytes(b"x" * (len(magic) + 5))
    assert not pointer.is_pointer_file(other)
    assert not pointer.is_pointer_file(tmp_path)  # a directory
    assert not pointer.is_pointer_file(tmp_path / "missing")


def test_ui_questionary_is_imported_lazily(monkeypatch):
    fake = object()
    monkeypatch.setitem(sys.modules, "questionary", fake)
    assert ui._questionary() is fake


def test_warm_up_never_raises(tmp_path, monkeypatch):
    server = daemon.DaemonServer.__new__(daemon.DaemonServer)
    monkeypatch.setattr(daemon.daemon_common, "ALLOWED_COMMANDS", frozenset({"status", "no-such-command"}))
    server.warm_up()  # unknown command names are tolerated


def test_read_status_writes_launcher_discovery(tmp_path, monkeypatch):
    state = {"endpoint": "e", "pid": 1}
    seen = []
    monkeypatch.setattr(daemon_client, "_read_state", lambda *a: state)
    monkeypatch.setattr(daemon_client, "_connect", lambda ep: type("C", (), {"close": lambda s: None})())
    monkeypatch.setattr(daemon_client, "_maybe_write_launcher_discovery", lambda *a: seen.append(a))
    assert daemon_client.read_status(tmp_path, "1.0") == state
    assert len(seen) == 1


def test_read_status_dead_endpoint_returns_none(tmp_path, monkeypatch):
    def boom(ep):
        raise OSError("gone")

    monkeypatch.setattr(daemon_client, "_read_state", lambda *a: {"endpoint": "e"})
    monkeypatch.setattr(daemon_client, "_connect", boom)
    assert daemon_client.read_status(tmp_path, "1.0") is None


def test_gc_is_a_daemon_command():
    from python.av_engine import daemon_common

    assert "gc" in daemon_common.ALLOWED_COMMANDS
