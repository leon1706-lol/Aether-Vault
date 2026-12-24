"""The runtime's side of the Linux module: the interface records, the commands, and which files the kernel path takes.
The module itself runs in virtual machines (`packaging/aether-vault-kmod/tests/vm`)."""
from __future__ import annotations

import ctypes
import hashlib
import json
import subprocess
import sys
import threading
import types
from pathlib import Path

import pytest
from click.testing import CliRunner

from av_cli.main import cli
from av_driver import api, kernel
from av_driver.cache.memory import MemoryCache
from av_driver.cache.service import ObjectService
from av_driver.cache.store import Cache
from av_driver.errors import DriverError
from av_driver.fs.adapters.kernel import KernelAdapter
from av_driver.io.engine import Engine
from av_sdk.storage import FileEntry, Piece, Snapshot

SOURCE = Path(__file__).resolve().parents[3] / "packaging" / "aether-vault-kmod"


def test_the_record_matches_the_header():
    header = (SOURCE / "src" / "avfs_uapi.h").read_text()
    assert f"#define AVFS_ABI_VERSION {kernel.ABI}" in header and f"#define AVFS_ADD_VERITY {kernel.ADD_VERITY}u" in header
    assert kernel._ADD.size == 40  # four 32-bit and three 64-bit fields, no padding
    assert kernel.IOC_VERSION == 0x8004A701 and kernel.IOC_ADD == 0x4028A702 and kernel.IOC_SEAL == 0x0000A703


def test_loaded_reads_the_file_system_list(tmp_path):
    listed = tmp_path / "filesystems"
    listed.write_text("nodev\ttmpfs\nnodev\tavfs_lite\n")
    assert kernel.loaded(str(listed))
    listed.write_text("nodev\ttmpfs\next4\n")
    assert not kernel.loaded(str(listed)) and not kernel.loaded(str(tmp_path / "absent"))


def test_add_hands_over_one_checked_copy(tmp_path, monkeypatch):
    copy = tmp_path / "copy"
    copy.write_bytes(b"12345")
    seen: list[tuple] = []

    def ioctl(fd, request, record=None):
        if record is not None:
            fields = kernel._ADD.unpack(record)
            seen.append((fd, request, fields, ctypes.string_at(fields[4], fields[3])))
        else:
            seen.append((fd, request))

    monkeypatch.setitem(sys.modules, "fcntl", types.SimpleNamespace(ioctl=ioctl))
    kernel.add(7, "a/ü.bin", str(copy), 5, 12.9, verity=True)
    kernel.seal(7)
    fd, request, fields, name = seen[0]
    assert (fd, request, name) == (7, kernel.IOC_ADD, "a/ü.bin".encode())
    assert fields[0] == 1 and fields[1] == kernel.ADD_VERITY and fields[3] == len(name) and fields[5:] == (5, 12)
    assert seen[1] == (7, kernel.IOC_SEAL)
    with pytest.raises(DriverError):
        kernel.add(7, "../x", str(copy), 5, 0)

    def refuses(*_):
        raise OSError(26, "Text file busy")

    monkeypatch.setitem(sys.modules, "fcntl", types.SimpleNamespace(ioctl=refuses))
    with pytest.raises(DriverError, match="Text file busy"):
        kernel.add(7, "x", str(copy), 5, 0)


def test_fs_verity_is_used_where_the_file_system_has_it(tmp_path, monkeypatch):
    copy = tmp_path / "copy"
    copy.write_bytes(b"x")
    answers: list[int | None] = [None, 17, 95]

    def ioctl(fd, request, record):
        assert request == 0x40806685 and len(record) == 128
        code = answers.pop(0)
        if code is not None:
            raise OSError(code, "no")

    monkeypatch.setitem(sys.modules, "fcntl", types.SimpleNamespace(ioctl=ioctl))
    assert [kernel.seal_file(str(copy)) for _ in range(3)] == [True, True, False]


def test_mounting_and_a_busy_unmount(monkeypatch):
    calls: list[tuple] = []
    monkeypatch.setattr(kernel.os, "getuid", lambda: 1000, raising=False)

    class Libc:
        busy = True

        def mount(self, *args):
            calls.append(args)
            return 0

        def umount2(self, point, flags):
            calls.append((point, flags))
            return -1 if flags == 0 and self.busy else 0

    kernel.mount("/m", Libc())
    kernel.mount("/m", Libc(), shared=True)
    assert calls.pop()[4] == b"uid=1000,shared"
    kernel.unmount("/m", Libc())
    assert calls[0][2] == b"avfs_lite" and calls[0][4] == b"uid=1000" and calls[-1] == (b"/m", 2)

    class Refusing(Libc):
        def mount(self, *args):
            return -1

        def umount2(self, point, flags):
            return -1

    with pytest.raises(DriverError):
        kernel.mount("/m", Refusing())
    with pytest.raises(DriverError):
        kernel.unmount("/m", Refusing())


def test_install_and_remove_steps(tmp_path, monkeypatch):
    steps = kernel.install_steps(kernel.source_folder())
    assert [step[0] for step in steps] == ["cp", "dkms", "modprobe"] and str(SOURCE / "src") in steps[0]
    assert kernel.remove_steps()[0] == ["modprobe", "-r", "avfs_lite"]
    with pytest.raises(DriverError):
        kernel.source_folder(str(tmp_path))
    ran: list[list[str]] = []

    def run(command, **_):
        ran.append(command)
        return subprocess.CompletedProcess(command, 1 if command[0] == "dkms" else 0, "", "boom")

    monkeypatch.setattr(kernel.subprocess, "run", run)
    with pytest.raises(DriverError, match="boom"):
        kernel.run_steps([["cp", "x", str(tmp_path / "made")], ["dkms", "install", "y"]])
    assert (tmp_path / "made").is_dir() and len(ran) == 2
    kernel.run_steps([["modprobe", "-r", "avfs_lite"]])


def test_the_commands_say_what_they_would_do(monkeypatch):
    def av(*args, code=0):
        result = CliRunner().invoke(cli, ["--output", "json", "driver", "kernel", *args])
        assert result.exit_code == code, result.output
        return json.loads(result.output)

    status = av("status")["data"]
    assert status["loaded"] is kernel.loaded()
    if not sys.platform.startswith("linux"):
        assert status["available"] is False and status["note"]
        assert av("install", "--yes", code=15)["error"]["code"] == "validation"
    monkeypatch.setattr(kernel, "status", lambda: {"available": True, "headers": True, "dkms": True, "kernel": "6.12",
                                                   "loaded": False, "installed": False, "note": ""})
    monkeypatch.setattr(api.os, "geteuid", lambda: 1000, raising=False)
    assert av("install", code=15)["error"]["code"] == "validation"  # no --yes
    assert "root" in av("install", "--yes", code=15)["error"]["message"]
    ran: list = []
    monkeypatch.setattr(api.os, "geteuid", lambda: 0, raising=False)
    monkeypatch.setattr(kernel, "run_steps", ran.append)
    assert av("remove", "--yes")["ok"] and ran[0] == kernel.remove_steps()
    monkeypatch.setattr(kernel, "status", lambda: {"available": True, "headers": False, "dkms": False, "kernel": "6.12",
                                                   "loaded": False, "installed": False, "note": ""})
    assert av("install", "--yes", code=28)["error"]["code"] == "driver_required"


class _Objects:
    def __init__(self, data: dict[str, bytes]) -> None:
        self.data = data

    def capabilities(self):
        return types.SimpleNamespace(range_reads=False)

    def read(self, digest, start=0, end=None, cancel=None):
        yield self.data[digest][start:end]


@pytest.fixture
def version(tmp_path):
    parts = [b"a" * 70_000, b"b" * 30_000]
    digests = [hashlib.sha256(p).hexdigest() for p in parts]
    whole = b"".join(parts)
    files = {
        "one": FileEntry("one", 70_000, digests[0], "data", "whole", (Piece(digests[0], 0, 70_000, "one"),)),
        "two/layers": FileEntry("two/layers", 100_000, hashlib.sha256(whole).hexdigest(), "data", "layered",
                                (Piece(digests[0], 0, 70_000, "a"), Piece(digests[1], 70_000, 30_000, "b"))),
        "none": FileEntry("none", 0, hashlib.sha256(b"").hexdigest(), "data", "whole", ()),
    }
    cache = Cache(tmp_path / "cache", budget_bytes=1 << 30)
    engine = Engine(_Objects(dict(zip(digests, parts))), cache.partial_dir(), workers=2, inflight_bytes=1 << 24)
    service = ObjectService(cache, engine, "t", MemoryCache(1 << 20))
    host = types.SimpleNamespace(service=service, snapshot=Snapshot("c" * 64, "main", 0.0, files), writable=False)
    yield host, whole
    engine.close()
    cache.close()


def test_every_file_becomes_one_whole_protected_copy(version):
    host, whole = version
    copies = {path: (Path(copy), size) for path, copy, size in KernelAdapter()._copies(host, "pin")}
    assert sorted(copies) == ["none", "one", "two/layers"]
    assert copies["two/layers"][0].read_bytes() == whole and copies["one"][0].read_bytes() == whole[:70_000]
    assert copies["none"][0].read_bytes() == b"" and copies["none"][1] == 0


def test_the_kernel_path_refuses_what_it_cannot_serve(version):
    host, _whole = version
    host.writable = True
    with pytest.raises(DriverError):
        KernelAdapter()._copies(host, "pin")
    host.writable = False
    host.service.cache.budget = 1000  # too small for a second, joined copy
    with pytest.raises(DriverError):
        KernelAdapter()._copies(host, "pin")
    host.snapshot = Snapshot("c" * 64, "main", 0.0, {"a/../b": host.snapshot.files["none"]})
    with pytest.raises(DriverError):
        KernelAdapter()._copies(host, "pin")
    assert KernelAdapter().available() is (sys.platform.startswith("linux") and kernel.loaded())


def _point(tmp_path):
    """The mount folder: only opened and handed to the (faked) kernel."""
    point = tmp_path / "point"
    if sys.platform == "win32":
        point.write_bytes(b"")  # Windows cannot open a folder with os.open
    else:
        point.mkdir()
    return point


def _fake_kernel(monkeypatch, calls, refuse=False):
    def add(folder, path, copy, size, mtime, verity=False):
        if refuse:
            raise DriverError("mount_failed", "the kernel refused it")
        calls.append(("add", path, size))

    monkeypatch.setattr(kernel, "mount", lambda point, shared=False: calls.append(("mount", shared)))
    monkeypatch.setattr(kernel, "add", add)
    monkeypatch.setattr(kernel, "seal", lambda folder: calls.append(("seal",)))
    monkeypatch.setattr(kernel, "seal_file", lambda copy: False)
    monkeypatch.setattr(kernel, "unmount", lambda point: calls.append(("unmount",)))


def test_serving_hands_every_copy_to_the_kernel_until_unmounted(version, tmp_path, monkeypatch):
    host, _whole = version
    host.tree = types.SimpleNamespace(timestamp=12.0)
    point = _point(tmp_path)
    calls: list[tuple] = []
    _fake_kernel(monkeypatch, calls)
    adapter, up = KernelAdapter(), threading.Event()
    served = threading.Thread(target=adapter.serve, args=(host, str(point), up.set), daemon=True)
    served.start()
    assert up.wait(20)
    assert calls == [("mount", False), ("add", "none", 0), ("add", "one", 70_000), ("add", "two/layers", 100_000), ("seal",)]
    adapter.unmount(str(point))
    served.join(20)
    assert not served.is_alive() and calls[-1] == ("unmount",)
    adapter.unmount(str(point))  # a second time finds nothing to stop


def test_a_refused_file_takes_the_mount_down_again(version, tmp_path, monkeypatch):
    host, _whole = version
    host.tree = types.SimpleNamespace(timestamp=12.0)
    point = _point(tmp_path)
    calls: list[tuple] = []
    _fake_kernel(monkeypatch, calls, refuse=True)
    with pytest.raises(DriverError, match="refused"):
        KernelAdapter().serve(host, str(point), lambda: None)
    assert calls[-1] == ("unmount",)
