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
from av_driver.core import nativecore, runtime, state  # noqa: E402
from av_driver.cache.memory import MemoryCache  # noqa: E402
from av_driver.cache.service import ObjectService  # noqa: E402
from av_driver.cache.store import Cache  # noqa: E402
from av_driver.fs import nativehost  # noqa: E402
from av_driver.fs.adapters import linux  # noqa: E402
from av_driver.fs.host import MountHost  # noqa: E402
from av_driver.fs.tree import DIR  # noqa: E402
from av_driver.io.engine import Engine  # noqa: E402
from av_sdk import storage  # noqa: E402
from click.testing import CliRunner  # noqa: E402


@pytest.fixture(autouse=True)
def compiled_core_chosen(monkeypatch):
    monkeypatch.delenv("AV_DRIVER_CORE", raising=False)  # these tests are about the compiled core


def av(*args):
    result = CliRunner().invoke(cli, list(args))
    assert result.exit_code == 0, result.output


@pytest.fixture(params=["python", "compiled"])
def mounted(repo, tmp_path, request):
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
    service = ObjectService(cache, engine, "local:test", MemoryCache(1 << 24))
    if request.param == "compiled":
        if nativecore.built() is None:
            pytest.skip("the compiled core was not built here")
        host = nativehost.plain_host(snapshot, service, None, None, True)
        assert isinstance(host, nativehost.NativeHost)
    else:
        host = MountHost(snapshot, service)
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


def test_compiled_listings_and_attributes_need_no_python(mounted, monkeypatch):
    point, snapshot, host = mounted
    if not isinstance(host, nativehost.NativeHost):
        pytest.skip("only the compiled callbacks")
    asked = []
    for name in ("getattr", "readdir", "open"):
        real = getattr(host, name)
        monkeypatch.setattr(host, name, lambda *a, _name=name, _real=real: asked.append(_name) or _real(*a))
    assert sorted(os.listdir(point)) == ["data", "empty.txt", "train.py"]
    found = os.stat(point / "data" / "a.dat")
    assert (found.st_size, found.st_mode & 0o777, found.st_nlink) == (3_000_000, 0o444, 1)
    assert os.stat(point / "data").st_mode & 0o777 == 0o555
    with open(point / "train.py", "rb") as handle:
        assert handle.read() == b"print('hi')\n"
    assert asked == []


def test_a_listing_says_what_each_name_is(mounted):
    point, _, _ = mounted
    with os.scandir(point) as listing:
        entries = {entry.name: entry for entry in listing}
    linux.FuseAdapter().unmount(str(point))  # an entry without a type would now have to ask, and get nothing
    assert entries["data"].is_dir(follow_symlinks=False) and entries["train.py"].is_file(follow_symlinks=False)


def walk(folder):
    """Every path below `folder`. This process also serves the mount, so only calls that release the interpreter lock may
    touch it: `rglob` and `os.walk` can ask `DirEntry.is_dir`, which holds it while the kernel waits for an answer."""
    for name in os.listdir(folder):
        path = folder / name
        yield path
        if path.is_dir():
            yield from walk(path)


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


def test_a_writable_folder_reports_what_python_would(repo, tmp_path):
    core = nativecore.built()
    if core is None:
        pytest.skip("the compiled core was not built here")
    (repo / "data").mkdir()
    (repo / "data" / "a.dat").write_bytes(os.urandom(100_000))
    (repo / "data" / "deep").mkdir()
    (repo / "data" / "deep" / "b.txt").write_text("b")
    (repo / "train.py").write_text("print('hi')\n")
    av("add", ".")
    av("commit", "-m", "one", "--no-upload")
    repository = storage.open_repository(repo)
    snapshot = repository.resolve("HEAD")
    cache = Cache(tmp_path / "cache", budget_bytes=100_000_000)
    engine = Engine(repository.objects, cache.partial_dir())
    service = ObjectService(cache, engine, "local:test", MemoryCache(1 << 24))
    host = nativehost.NativeOverlay(core, nativehost.index_tree(snapshot), snapshot, service, tmp_path / "upper")
    point = tmp_path / "mnt"
    point.mkdir()
    adapter, ready = linux.FuseAdapter(), threading.Event()
    thread = threading.Thread(target=adapter.serve, args=(host, str(point), ready.set), daemon=True)
    thread.start()
    assert ready.wait(20), "the mount did not come up"

    def check(why):
        seen = [point, *sorted(walk(point))]
        for path in seen:
            relative = path.relative_to(point).as_posix()
            found, said = os.stat(path), host.getattr(linux.resolve(host, "" if relative == "." else relative))
            assert (found.st_mode & 0o7777, found.st_nlink, found.st_mtime) == (said.mode, said.nlink, pytest.approx(said.mtime, abs=1e-3)), (why, relative)
            assert said.kind == DIR or found.st_size == said.size, (why, relative)
        return [p.relative_to(point).as_posix() for p in seen[1:]]

    try:
        asked, real = [], host.getattr
        host.getattr = lambda ino: asked.append(ino) or real(ino)
        assert (point / "data" / "deep" / "b.txt").stat().st_size == 1 and asked == []  # unchanged: no Python
        host.getattr = real
        assert check("nothing changed") == ["data", "data/a.dat", "data/deep", "data/deep/b.txt", "train.py"]
        with open(point / "data" / "a.dat", "ab") as handle:
            handle.write(b"more")
        check("a file grew")
        assert (point / "data" / "a.dat").stat().st_size == 100_004
        os.chmod(point / "train.py", 0o755)
        check("a mode changed")
        (point / "new").mkdir()
        (point / "new" / "file").write_text("x")
        check("new names")
        os.rename(point / "data" / "deep", point / "new" / "deep")
        check("a folder moved")
        (point / "train.py").unlink()
        assert check("a file is gone") == ["data", "data/a.dat", "new", "new/deep", "new/deep/b.txt", "new/file"]
        assert (point / "new" / "deep" / "b.txt").read_text() == "b"
    finally:
        adapter.unmount(str(point))
        thread.join(10)
        engine.close()
        cache.close()
