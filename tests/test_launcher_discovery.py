"""The discovery file the native launcher reads: written by the daemon itself, idempotent, never speculative."""
import json

from python.av_engine import daemon_common
from python.av_engine import daemon_client


def test_not_written_without_launcher_env(tmp_path, monkeypatch):
    monkeypatch.delenv("AV_LAUNCHER_EXE", raising=False)
    monkeypatch.delenv("AV_LAUNCHER_REPO", raising=False)
    assert daemon_common.write_launcher_discovery(tmp_path, 1, "1.0", "ep", 7) is False


def test_written_once_and_rewritten_on_change(tmp_path, monkeypatch):
    monkeypatch.setenv("AV_LAUNCHER_EXE", "C:/x/av.exe")
    monkeypatch.setenv("AV_LAUNCHER_REPO", str(tmp_path))
    monkeypatch.setattr(daemon_common, "user_runtime_dir", lambda: tmp_path / "run")
    assert daemon_common.write_launcher_discovery(tmp_path, 1, "1.0", "ep", 7) is True
    path = daemon_common.launcher_discovery_file("C:/x/av.exe", str(tmp_path))
    first = json.loads(path.read_text(encoding="utf-8"))
    assert first["endpoint"] == "ep" and first["pid"] == 7 and first["key_path"].endswith(".key")
    stamp = path.stat().st_mtime_ns
    assert daemon_common.write_launcher_discovery(tmp_path, 1, "1.0", "ep", 7) is True
    assert path.stat().st_mtime_ns == stamp
    assert daemon_common.write_launcher_discovery(tmp_path, 1, "1.0", "other", 8) is True
    assert json.loads(path.read_text(encoding="utf-8"))["endpoint"] == "other"


def test_unwritable_runtime_dir_is_silent(tmp_path, monkeypatch):
    monkeypatch.setenv("AV_LAUNCHER_EXE", "e")
    monkeypatch.setenv("AV_LAUNCHER_REPO", "r")
    blocker = tmp_path / "file"
    blocker.write_text("x")
    monkeypatch.setattr(daemon_common, "user_runtime_dir", lambda: blocker / "run")
    assert daemon_common.write_launcher_discovery(tmp_path, 1, "1.0", "ep", 7) is False


def test_client_wrapper_uses_state_and_ignores_incomplete_state(tmp_path, monkeypatch):
    monkeypatch.setenv("AV_LAUNCHER_EXE", "e")
    monkeypatch.setenv("AV_LAUNCHER_REPO", "r")
    monkeypatch.setattr(daemon_common, "user_runtime_dir", lambda: tmp_path / "run")
    daemon_client._maybe_write_launcher_discovery(tmp_path, "1.0", {"endpoint": "ep", "pid": 3})
    assert daemon_common.launcher_discovery_file("e", "r").is_file()
    daemon_client._maybe_write_launcher_discovery(tmp_path, "1.0", {})
