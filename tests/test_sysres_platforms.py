"""sysres on Linux and macOS code paths, driven by faked /proc files and subprocess output."""
import builtins
import io
import os
import subprocess
import sys
import threading
from types import SimpleNamespace

import pytest

from python.av_engine import sysres

PROC_STAT = "42 (my proc) S 7 0 0\n"


def fake_files(monkeypatch, files):
    real_open = builtins.open

    def fake_open(path, *a, **k):
        key = str(path).replace("\\", "/")
        if key in files:
            return io.StringIO(files[key])
        if key.startswith("/proc"):
            raise FileNotFoundError(key)
        return real_open(path, *a, **k)

    monkeypatch.setattr(builtins, "open", fake_open)


def run_result(out="", rc=0):
    return lambda *a, **k: subprocess.CompletedProcess(a, rc, out, "")


def test_proc_status_and_meminfo_parsing(monkeypatch):
    fake_files(monkeypatch, {"/proc/9/status": "Name: x\nVmHWM:   2048 kB\nVmRSS: 1024 kB\n",
                             "/proc/meminfo": "MemTotal: 4096 kB\nMemAvailable: 1024 kB\n",
                             "/proc/self/statm": "100 25 3\n"})
    assert sysres._proc_status_kb(9, "VmHWM") == 2.0
    assert sysres._proc_status_kb(9, "Missing") is None
    assert sysres._proc_status_kb(10, "VmHWM") is None
    assert sysres._meminfo_mb("MemTotal") == 4.0 and sysres._meminfo_mb("Nope") is None
    assert sysres._linux_self_rss_mb() > 0
    fake_files(monkeypatch, {})
    assert sysres._meminfo_mb("MemTotal") is None


def test_posix_descendants_on_linux_and_macos(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    fake_files(monkeypatch, {"/proc/2/stat": "2 (a) S 1 x\n", "/proc/3/stat": "3 (b c) S 2 x\n", "/proc/4/stat": "garbage"})
    monkeypatch.setattr(os, "listdir", lambda p: ["2", "3", "4", "self", "5"])
    assert sorted(sysres._posix_descendants(1)) == [2, 3]
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(subprocess, "run", run_result("  2 1\n 3 2\nbad\n 9 8\n"))
    assert sorted(sysres._posix_descendants(1)) == [2, 3]


def test_darwin_probes(monkeypatch):
    monkeypatch.setattr(subprocess, "run", run_result("2048\n"))
    assert sysres._darwin_rss_mb(1) == 2.0
    monkeypatch.setattr(subprocess, "run", run_result("", rc=1))
    assert sysres._darwin_rss_mb(1) is None and sysres._darwin_total_mb() is None
    monkeypatch.setattr(subprocess, "run", run_result(str(8 * 1024 * 1024)))
    assert sysres._darwin_total_mb() == 8.0
    vm = "page size of 4096 bytes\nPages free:  256.\nPages inactive:  256.\n"
    monkeypatch.setattr(subprocess, "run", run_result(vm))
    assert sysres._darwin_available_mb() == 2.0
    monkeypatch.setattr(subprocess, "run", run_result("Pages free: 1.\n"))
    assert sysres._darwin_available_mb() is None
    monkeypatch.setattr(subprocess, "run", run_result("", rc=1))
    assert sysres._darwin_available_mb() is None


def test_public_probes_on_linux(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    fake_files(monkeypatch, {"/proc/self/statm": "100 256 3\n", "/proc/self/status": "VmHWM: 4096 kB\n",
                             "/proc/meminfo": "MemTotal: 8192 kB\nMemAvailable: 2048 kB\n", "/proc/77/status": "VmHWM: 1024 kB\nVmRSS: 512 kB\n"})
    assert sysres.current_rss_mb() > 0
    assert sysres.peak_rss_mb() == 4.0
    assert sysres.total_ram_mb() == 8.0 and sysres.available_mb() == 2.0
    assert sysres.child_peak_rss_mb(77) == 1.0
    assert sysres._posix_current_rss_mb(77) == 0.5


def test_public_probes_on_macos(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    import types

    fake_resource = types.SimpleNamespace(RUSAGE_SELF=0, getrusage=lambda who: types.SimpleNamespace(ru_maxrss=3 * 1024 * 1024))
    monkeypatch.setitem(sys.modules, "resource", fake_resource)
    assert sysres.current_rss_mb() == 3.0 and sysres.peak_rss_mb() == 3.0
    monkeypatch.setattr(subprocess, "run", run_result(str(2 * 1024 * 1024)))
    assert sysres.total_ram_mb() == 2.0
    monkeypatch.setattr(sysres, "_darwin_available_mb", lambda: None)
    assert sysres.available_mb() is None
    monkeypatch.setattr(sysres, "_darwin_available_mb", lambda: 5.0)
    assert sysres.available_mb() == 5.0
    monkeypatch.setattr(sysres, "_darwin_rss_mb", lambda pid: 7.0)
    assert sysres.child_peak_rss_mb(5) == 7.0
    monkeypatch.setattr(sysres, "_darwin_rss_mb", lambda pid: None)
    assert sysres.child_peak_rss_mb(5) is None


def test_probes_swallow_errors(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    fake_files(monkeypatch, {})
    assert sysres.current_rss_mb() is None
    assert sysres.peak_rss_mb() is None
    assert sysres.total_ram_mb() is None and sysres.available_mb() is None
    assert sysres.child_peak_rss_mb(1) is None
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sysres, "_win_open_process", lambda pid: None)
    assert sysres.child_peak_rss_mb(1) is None
    closed = []
    monkeypatch.setattr(sysres, "_win_open_process", lambda pid: "h")
    monkeypatch.setattr(sysres, "_win_process_memory", lambda h: (1.0, 2.0))
    monkeypatch.setattr(sysres, "_win_close_handle", closed.append)
    assert sysres.child_peak_rss_mb(1) == 2.0 and closed == ["h"]
    monkeypatch.setattr(sysres, "_win_process_memory", lambda h: None)
    assert sysres.child_peak_rss_mb(1) is None


def test_sampler_posix_paths(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    readings = {1: 10.0, 2: 5.0, 3: None}
    monkeypatch.setattr(sysres, "_posix_current_rss_mb", lambda pid: readings[pid])
    monkeypatch.setattr(sysres, "_proc_status_kb", lambda pid, key: {1: 12.0}.get(pid))
    monkeypatch.setattr(sysres, "_posix_descendants", lambda pid: [2, 3])
    sampler = sysres.ChildRssSampler(SimpleNamespace(pid=1), include_descendants=True)
    sampler.start()
    sampler.sample()
    sampler.stop()
    assert sampler.source == "linux-vmhwm" and sampler.peak_mb == 15.0 and sampler.largest_process_peak_mb == 12.0
    monkeypatch.setattr(sys, "platform", "darwin")
    sampler = sysres.ChildRssSampler(SimpleNamespace(pid=1), include_descendants=True)
    sampler.start()
    sampler.stop()
    assert sampler.source == "darwin-ps" and sampler.largest_process_peak_mb == 10.0


def test_sampler_without_readings_is_unavailable(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(sysres, "_posix_current_rss_mb", lambda pid: None)
    sampler = sysres.ChildRssSampler(SimpleNamespace(pid=1))
    sampler.start()
    assert sampler.sample() is None
    sampler.stop()
    assert sampler.source == "unavailable"


def test_sampler_survives_descendant_and_sample_errors(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")

    def boom(pid):
        raise RuntimeError

    monkeypatch.setattr(sysres, "_posix_descendants", boom)
    monkeypatch.setattr(sysres, "_posix_current_rss_mb", boom)
    sampler = sysres.ChildRssSampler(SimpleNamespace(pid=1), include_descendants=True)
    sampler._lock = threading.Lock()
    assert sampler._pids() == [1]
    assert sampler.sample() is None


def test_sampler_windows_paths(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    state = {"open_fail": {2}, "mem": {1: (3.0, 4.0), 5: None}}

    def open_process(pid):
        if pid == 9:
            raise RuntimeError
        return None if pid in state["open_fail"] else f"h{pid}"

    monkeypatch.setattr(sysres, "_win_open_process", open_process)
    monkeypatch.setattr(sysres, "_win_process_memory", lambda h: state["mem"].get(int(h[1:]), (1.0, 1.0)))
    monkeypatch.setattr(sysres, "_win_descendants", lambda pid: [2, 5, 9])
    closed = []
    monkeypatch.setattr(sysres, "_win_close_handle", lambda h: (closed.append(h), (_ for _ in ()).throw(RuntimeError()))[0])
    sampler = sysres.ChildRssSampler(SimpleNamespace(pid=1), include_descendants=True)
    sampler.start()
    sampler.sample()
    sampler.stop()
    assert sampler.source == "win32-peak-ws" and sampler.peak_mb >= 4.0 and closed
    assert sampler._handles == {}


def test_sampler_windows_final_read_raises_and_raises_peak(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sysres, "_win_open_process", lambda pid: "h")
    calls = {"n": 0}

    def memory(h):
        calls["n"] += 1
        if calls["n"] > 2:
            raise RuntimeError
        return (1.0, 9.0) if calls["n"] == 2 else (1.0, 1.0)

    monkeypatch.setattr(sysres, "_win_process_memory", memory)
    monkeypatch.setattr(sysres, "_win_close_handle", lambda h: None)
    sampler = sysres.ChildRssSampler(SimpleNamespace(pid=1))
    sampler.start()
    sampler.stop()
    assert sampler.peak_mb is not None


def test_run_measured_timeout_kills_the_child():
    with pytest.raises(subprocess.TimeoutExpired):
        sysres.run_measured([sys.executable, "-c", "import time; time.sleep(30)"], timeout=0.5, capture_output=True)


def test_probe_failures_return_none(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")

    def boom():
        raise RuntimeError

    monkeypatch.setattr(sysres, "_win_self_memory", boom)
    monkeypatch.setattr(sysres, "_win_global_memory", boom)
    assert sysres.peak_rss_mb() is None
    assert sysres.total_ram_mb() is None and sysres.available_mb() is None
    monkeypatch.setattr(sysres, "_win_open_process", boom)
    assert sysres.child_peak_rss_mb(1) is None


def test_posix_current_rss_on_linux_reads_vmrss(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(sysres, "_proc_status_kb", lambda pid, key: 6.0)
    assert sysres._posix_current_rss_mb(3) == 6.0


def test_windows_sampler_skips_exited_pids(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sysres, "_win_open_process", lambda pid: "h")
    monkeypatch.setattr(sysres, "_win_process_memory", lambda h: (1.0, 1.0))
    sampler = sysres.ChildRssSampler(SimpleNamespace(pid=1))
    sampler._exited = {1}
    sampler._lock = threading.Lock()
    assert sampler._sample_win() is None


def test_windows_memory_calls_reject_invalid_handles():
    if sys.platform != "win32":
        pytest.skip("Windows API")
    assert sysres._win_process_memory(0xDEAD) is None


def test_a_container_memory_limit_caps_what_is_left(tmp_path, monkeypatch):
    assert sysres._cgroup_room_mb(str(tmp_path)) is None
    (tmp_path / "memory.max").write_text("max\n")
    (tmp_path / "memory.current").write_text("0\n")
    assert sysres._cgroup_room_mb(str(tmp_path)) is None
    (tmp_path / "memory.max").write_text(f"{512 << 20}\n")
    (tmp_path / "memory.current").write_text(f"{128 << 20}\n")
    assert sysres._cgroup_room_mb(str(tmp_path)) == 384
    monkeypatch.setattr(sysres.sys, "platform", "linux")
    monkeypatch.setattr(sysres, "_meminfo_mb", lambda _key: 16000.0)
    monkeypatch.setattr(sysres, "_cgroup_room_mb", lambda: 384.0)
    assert sysres.available_mb() == 384.0
