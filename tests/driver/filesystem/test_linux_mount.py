"""A real FUSE mount of a real repository snapshot, read by ordinary programs. Runs where /dev/fuse and mfusepy exist (the Linux
container job); everywhere else it is skipped, and the adapter-neutral behaviour is covered by test_host.py."""
from __future__ import annotations

import errno
import hashlib
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

mfusepy = pytest.importorskip("mfusepy")
pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux") or not os.path.exists("/dev/fuse"), reason="needs Linux with /dev/fuse")

from av_cli.main import cli  # noqa: E402
from av_driver import api  # noqa: E402
from av_driver.core import runtime, state  # noqa: E402
from av_driver.cache.memory import MemoryCache  # noqa: E402
from av_driver.cache.service import ObjectService  # noqa: E402
from av_driver.cache.store import Cache  # noqa: E402
from av_driver.fs.adapters import linux  # noqa: E402
from av_driver.fs.host import MountHost  # noqa: E402
from av_driver.io.engine import Engine  # noqa: E402
from av_sdk import storage  # noqa: E402
from click.testing import CliRunner  # noqa: E402


def av(*args):
    result = CliRunner().invoke(cli, list(args))
    assert result.exit_code == 0, result.output


@pytest.fixture
def mounted(repo, tmp_path):
    (repo / "train.py").write_text("print('hi')\n")
    (repo / "data").mkdir()
    (repo / "data" / "a.dat").write_bytes(os.urandom(3_000_000))
    (repo / "empty.txt").write_text("")
    av("add", ".")
    av("commit", "-m", "one", "--no-upload")
    repository = storage.open_repository(repo)
    snapshot = repository.resolve("HEAD")
    cache = Cache(tmp_path / "cache", budget_bytes=100_000_000)
    engine = Engine(repository.objects, cache.partial_dir())
    host = MountHost(snapshot, ObjectService(cache, engine, "local:test", MemoryCache(1 << 24)))
    point = tmp_path / "mnt"
    point.mkdir()
    adapter, ready = linux.FuseAdapter(), threading.Event()
    thread = threading.Thread(target=adapter.serve, args=(host, str(point), ready.set), daemon=True)
    thread.start()
    assert ready.wait(20), "the mount did not come up"
    yield point, snapshot, host
    adapter.unmount(str(point))
    thread.join(10)
    engine.close()
    cache.close()


def test_every_file_reads_as_the_commit_says(mounted):
    point, snapshot, _ = mounted
    for path, entry in snapshot.files.items():
        data = (point / path).read_bytes()
        assert len(data) == entry.size and hashlib.sha256(data).hexdigest() == entry.hash
    assert sorted(p.name for p in point.iterdir()) == ["data", "empty.txt", "train.py"]
    assert (point / "data" / "a.dat").stat().st_mtime == pytest.approx(snapshot.timestamp, abs=1e-3)


def test_partial_and_parallel_reads(mounted):
    point, snapshot, _ = mounted
    whole = (point / "data" / "a.dat").read_bytes()
    with open(point / "data" / "a.dat", "rb") as handle:
        handle.seek(1_234_567)
        assert handle.read(4096) == whole[1_234_567:1_234_567 + 4096]
    results = []

    def reader(i):
        with open(point / "data" / "a.dat", "rb") as handle:
            handle.seek(i * 1000)
            results.append(handle.read(50_000) == whole[i * 1000:i * 1000 + 50_000])

    threads = [threading.Thread(target=reader, args=(i,)) for i in range(32)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert all(results) and len(results) == 32


def test_writing_is_refused_and_unknown_names_do_not_exist(mounted):
    point, _, _ = mounted
    for action in (lambda: (point / "new").write_text("x"), lambda: (point / "train.py").write_text("x"), lambda: (point / "d").mkdir(),
                   lambda: (point / "train.py").unlink(), lambda: (point / "train.py").rename(point / "t2")):
        with pytest.raises(OSError) as caught:
            action()
        assert caught.value.errno in (errno.EROFS, errno.EACCES)
    with pytest.raises(FileNotFoundError):
        (point / "missing").read_bytes()
    with pytest.raises(OSError):
        os.stat(point / ".." / "etc")  # dot-dot goes to the real parent: it never resolves inside the mount


def test_ordinary_tools_see_a_normal_folder(mounted):
    point, snapshot, _ = mounted
    listing = subprocess.run(["ls", "-lR", str(point)], capture_output=True, text=True, check=True).stdout
    assert "a.dat" in listing and "train.py" in listing
    digest = subprocess.run(["sha256sum", str(point / "data" / "a.dat")], capture_output=True, text=True, check=True).stdout.split()[0]
    assert digest == snapshot.files["data/a.dat"].hash
    out = subprocess.run(["cp", "-r", str(point), str(Path(str(point) + "-copy"))], capture_output=True, text=True)
    assert out.returncode == 0


def test_a_shutdown_unmounts_and_keeps_unsaved_changes(repo, tmp_path_factory, monkeypatch):
    """What the system sends at shutdown and logoff is SIGTERM: the runtime leaves no dead folder behind."""
    elsewhere = tmp_path_factory.mktemp("shutdown")
    monkeypatch.setenv("AV_DRIVER_HOME", str(elsewhere / "driver"))
    (repo / "kept.txt").write_text("base")
    av("add", ".")
    av("commit", "-m", "one", "--no-upload")
    state.enable(["fs"])
    point = elsewhere / "overlay"
    point.mkdir()
    api.mount(str(point), repo=str(repo), mode="overlay")
    try:
        (point / "new.txt").write_text("not committed")
        pid = int(runtime.running()["pid"])
        os.kill(pid, signal.SIGTERM)
        end = time.time() + 30
        while (os.path.ismount(point) or runtime.running() is not None) and time.time() < end:
            time.sleep(0.1)
        assert not os.path.ismount(point) and runtime.running() is None
        api.mount(str(point), repo=str(repo), mode="overlay")
        assert (point / "new.txt").read_text() == "not committed"
    finally:
        api.unmount(str(point), discard=True)
        runtime.stop_runtime()


def test_a_reading_program_that_is_killed_leaves_nothing_open(mounted):
    point, _snapshot, host = mounted
    reader = ("import sys, time\nhandle = open(sys.argv[1], 'rb')\nhandle.read(4096)\nprint('reading', flush=True)\n"
              "time.sleep(60)\n")
    process = subprocess.Popen([sys.executable, "-c", reader, str(point / "data" / "a.dat")], stdout=subprocess.PIPE, text=True)
    try:
        assert process.stdout.readline().strip() == "reading" and host.open_count() == 1
    finally:
        process.kill()
        process.wait(20)
    end = time.time() + 20
    while host.open_count() and time.time() < end:
        time.sleep(0.05)
    assert host.open_count() == 0 and (point / "data" / "a.dat").stat().st_size == 3_000_000
