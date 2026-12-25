"""One behaviour on every filesystem adapter, checked through ordinary file calls: Dokany on Windows, FUSE on Linux and macOS.
Runs wherever an adapter is installed."""
from __future__ import annotations

import hashlib
import json
import os
import random
import struct
import subprocess
import sys
import unicodedata
import threading
import time

import pytest
from click.testing import CliRunner

from av_cli.main import cli
from av_driver.fs.adapters import default_adapter
from tests.driver.listing import listdir, walk_files
from av_driver.fs.manager import MountManager

ADAPTERS = [name for name in ("fuse3", "dokany", "projfs") if default_adapter(name) is not None]
pytestmark = pytest.mark.skipif(not ADAPTERS, reason="needs a filesystem driver (Dokany, ProjFS or fuse3)")

LONG = "/".join([f"long-folder-{n}-" + "x" * 25 for n in range(3)]) + "/leaf.txt"  # deep, within Windows' classic 260 characters
NAMES = ["caf\u00e9.txt", "cafe\u0301 decomposed.txt", "cafe\u0301.txt", "\u65e5\u672c\u8a9e.txt", "with space & (brackets).txt", LONG]
if sys.platform == "darwin":  # both spellings are one file there: the second would overwrite the first before the commit
    NAMES.remove("cafe\u0301.txt")


def av(*args):
    result = CliRunner().invoke(cli, list(args))
    assert result.exit_code == 0, result.output


def safetensors(layers: dict[str, bytes]) -> bytes:
    header, offset = {}, 0
    for name, data in layers.items():
        header[name] = {"dtype": "U8", "shape": [len(data)], "data_offsets": [offset, offset + len(data)]}
        offset += len(data)
    text = json.dumps(header).encode()
    return struct.pack("<Q", len(text)) + text + b"".join(layers.values())


@pytest.fixture(scope="module")
def committed(tmp_path_factory):
    """A repository with a layered file, a chunked file, an empty file, many small files and awkward names."""
    repo = tmp_path_factory.mktemp("conformance")
    rng = random.Random(7)
    files = {
        "model.safetensors": safetensors({f"layer{n}": rng.randbytes(200_000 + n) for n in range(12)}),
        "weights.pt": rng.randbytes(9_000_000),
        "empty.txt": b"",
        **{f"many/{n:04d}.txt": f"file {n}\n".encode() for n in range(1000)},
        **{name: name.encode("utf-8") for name in NAMES},
    }
    with pytest.MonkeyPatch.context() as patched:
        patched.chdir(repo)
        patched.setenv("AV_NO_DAEMON", "1")
        av("init", "--mode", "local", "--yes", "--no-repl")
        config = json.loads((repo / ".av" / "config").read_text())
        config["lfs_threshold_mb"] = 1
        (repo / ".av" / "config").write_text(json.dumps(config))
        for name, data in files.items():
            (repo / name).parent.mkdir(parents=True, exist_ok=True)
            (repo / name).write_bytes(data)
        av("add", ".")
        av("commit", "-m", "one", "--no-upload")
    return repo, files


@pytest.fixture(scope="module")
def plain_folder(committed, tmp_path_factory):
    """The same files outside any repository: a data source."""
    folder = tmp_path_factory.mktemp("plain")
    for name, data in committed[1].items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(data)
    return folder


@pytest.fixture(params=[(adapter, kind) for adapter in ADAPTERS for kind in ("version", "source")], ids="-".join)
def mounted(request, committed, plain_folder, tmp_path_factory, monkeypatch):
    repo, files = committed
    adapter, kind = request.param
    monkeypatch.setenv("AV_DRIVER_HOME", str(tmp_path_factory.mktemp("home")))
    point = tmp_path_factory.mktemp("point")
    manager = MountManager(default_adapter(adapter), wait=30)
    what = {"repo": {"kind": "local", "root": str(repo)}} if kind == "version" else {"source": str(plain_folder)}
    manager.mount({"path": str(point), "name": "c", **what})
    yield manager, point, files, repo
    manager.unmount_all()


def read(path) -> bytes:
    with open(path, "rb") as handle:
        return handle.read()


def test_every_file_is_listed_with_its_size_and_exact_content(mounted):
    _manager, point, files, _repo = mounted
    # FUSE-T on macOS returns names decomposed, as that system's own file systems may
    def form(name: str) -> str:
        return unicodedata.normalize("NFC", name) if sys.platform == "darwin" else name

    assert {form(n) for n in walk_files(point)} == {form(n) for n in files}
    for name, data in files.items():
        assert os.stat(point / name).st_size == len(data), name
        assert read(point / name) == data, name


def test_reads_at_every_piece_boundary_and_past_the_end(mounted):
    _manager, point, files, repo = mounted
    from av_sdk import storage

    snapshot = storage.open_repository(repo).resolve("HEAD")
    for name in ("model.safetensors", "weights.pt"):
        data, pieces = files[name], snapshot.files[name].pieces
        assert len(pieces) > 1, name
        with open(point / name, "rb", buffering=0) as handle:
            for piece in pieces:
                for at in (piece.offset - 1, piece.offset, piece.offset + 1):
                    for length in (1, 7):
                        if at < 0:
                            continue
                        handle.seek(at)
                        assert handle.read(length) == data[at:at + length], (name, at, length)
            handle.seek(len(data) - 3)
            assert handle.read(100) == data[-3:]
            handle.seek(len(data) + 5)
            assert handle.read(10) == b""


MANY_READERS = """
import hashlib, random, sys
from concurrent.futures import ThreadPoolExecutor

mounted, original = sys.argv[1], sys.argv[2]
data = open(original, "rb").read()


def slice_of(seed):
    rng = random.Random(seed)
    with open(mounted, "rb") as handle:
        for _ in range(5):
            at, length = rng.randrange(len(data)), rng.randrange(1, 300_000)
            handle.seek(at)
            if handle.read(length) != data[at:at + length]:
                return False
    return True


with ThreadPoolExecutor(64) as pool:
    assert all(pool.map(slice_of, range(64)))
print(hashlib.sha256(open(mounted, "rb").read()).hexdigest())
"""


def test_many_threads_of_another_process_read_at_once(mounted, tmp_path):
    """From another process, as any program is: the process that serves a mount can deadlock on its own reads."""
    _manager, point, files, _repo = mounted
    data = files["weights.pt"]
    (tmp_path / "original").write_bytes(data)
    out = subprocess.run([sys.executable, "-I", "-c", MANY_READERS, str(point / "weights.pt"), str(tmp_path / "original")],
                         capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == hashlib.sha256(data).hexdigest()


def test_a_memory_mapped_file_reads_the_same_bytes(mounted):
    """Mapped from another process, as any program is: Python keeps its lock while mapping, so the process that serves the mount
    must not be the one that maps from it."""
    _manager, point, files, _repo = mounted
    data = files["model.safetensors"]
    code = ("import hashlib,mmap,sys\n"
            "with open(sys.argv[1],'rb') as h, mmap.mmap(h.fileno(),0,access=mmap.ACCESS_READ) as v:\n"
            "    print(hashlib.sha256(v[:100]+v[-100:]+v[1000000:1000100]+v[:]).hexdigest())\n")
    out = subprocess.run([sys.executable, "-I", "-c", code, str(point / "model.safetensors")], capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == hashlib.sha256(data[:100] + data[-100:] + data[1_000_000:1_000_100] + data).hexdigest()


def test_errors_are_the_ordinary_ones(mounted):
    manager, point, _files, _repo = mounted
    with pytest.raises(FileNotFoundError):
        read(point / "nothing.txt")
    with pytest.raises(OSError):
        os.listdir(point / "empty.txt")
    with pytest.raises(OSError):
        read(point / "many")
    # from another process, as any program would: Windows sends ProjFS nothing about the serving process's own changes
    changes = ["os.remove('empty.txt')", "os.rename('many/0002.txt', 'moved.txt')", "open('many/0003.txt', 'wb').write(b'x')"]
    if manager.listing()[0]["adapter"] != "projfs":  # ProjFS cannot refuse a program's own new files: a named limit
        changes += ["open('new', 'wb').write(b'x')", "os.mkdir('d')"]
    for change in changes:
        code = f"import os,sys\nos.chdir(sys.argv[1])\ntry:\n    {change}\nexcept OSError:\n    sys.exit(7)\n"
        out = subprocess.run([sys.executable, "-I", "-c", code, str(point)], capture_output=True, text=True, timeout=60)
        assert out.returncode == 7, (change, out.returncode, out.stderr)


def test_a_branch_that_moves_never_changes_an_open_file(mounted, monkeypatch):
    manager, point, files, repo = mounted
    if manager.record("c")["commit"] == "":
        pytest.skip("a data source has no branch; a changed source file is refused (tests/driver/lake)")
    before = files["many/0001.txt"]
    with open(point / "many" / "0001.txt", "rb", buffering=0) as handle:
        monkeypatch.chdir(repo)
        monkeypatch.setenv("AV_NO_DAEMON", "1")
        (repo / "many" / "0001.txt").write_bytes(b"changed on the branch\n")
        try:
            av("add", "many/0001.txt")
            av("commit", "-m", "moved", "--no-upload")
            assert handle.read() == before and read(point / "many" / "0001.txt") == before
        finally:
            (repo / "many" / "0001.txt").write_bytes(before)
            av("add", "many/0001.txt")
            av("commit", "-m", "back", "--no-upload")


READING_UNTIL_GONE = """
import sys, threading

mounted, original = sys.argv[1], sys.argv[2]
data = open(original, "rb").read()
wrong, reading, stop = [], threading.Semaphore(0), threading.Event()


def reader():
    first = True
    while not stop.is_set():
        try:
            with open(mounted, "rb") as handle:
                got = handle.read()
        except OSError:
            break
        if got != data:
            if got:
                wrong.append(len(got))
            break  # nothing, or nothing left to see: the mount is gone
        if first:
            reading.release()
            first = False
    reading.release()


threads = [threading.Thread(target=reader, daemon=True) for _ in range(4)]
for thread in threads:
    thread.start()
reading.acquire()
print("reading", flush=True)
sys.stdin.readline()  # sent once the mount is gone: ProjFS may leave a file a reader held
stop.set()
for thread in threads:
    thread.join(60)
assert not any(thread.is_alive() for thread in threads), "a reader never came back"
assert not wrong, f"short reads were returned as whole files: {wrong}"
"""


def test_unmounting_while_programs_read_ends_cleanly(mounted, tmp_path):
    manager, point, files, _repo = mounted
    (tmp_path / "original").write_bytes(files["weights.pt"])
    child = subprocess.Popen([sys.executable, "-I", "-c", READING_UNTIL_GONE, str(point / "weights.pt"), str(tmp_path / "original")],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        assert child.stdout.readline().strip() == "reading"
        manager.unmount("c")
        _out, errors = child.communicate("stop\n", timeout=120)
    finally:
        child.kill()
    assert child.returncode == 0, errors


@pytest.mark.skipif("projfs" not in ADAPTERS, reason="needs Windows Projected File System")
def test_projfs_leaves_only_what_programs_put_there(committed, tmp_path_factory, monkeypatch):
    repo, files = committed
    monkeypatch.setenv("AV_DRIVER_HOME", str(tmp_path_factory.mktemp("home")))
    point = tmp_path_factory.mktemp("projected")
    manager = MountManager(default_adapter("projfs"), wait=30)
    spec = {"path": str(point), "repo": {"kind": "local", "root": str(repo)}, "name": "p"}
    from av_driver.errors import DriverError

    with pytest.raises(DriverError):
        manager.mount({**spec, "mode": "overlay"})
    manager.mount(spec)
    assert read(point / "many" / "0004.txt") == files["many/0004.txt"]
    (point / "many" / "mine.txt").write_bytes(b"mine")
    manager.unmount("p")
    assert listdir(point) == ["many"] and listdir(point / "many") == ["mine.txt"]
    os.remove(point / "many" / "mine.txt")
    os.rmdir(point / "many")
    manager.mount(spec)  # the folder can be used again
    assert read(point / "empty.txt") == b""
    manager.unmount("p")
    assert os.listdir(point) == []


@pytest.mark.skipif("projfs" not in ADAPTERS, reason="needs Windows Projected File System")
def test_projfs_never_gives_a_read_still_waiting_at_the_unmount_the_wrong_bytes(committed, tmp_path_factory, monkeypatch):
    """A read whose answer is slow while the mount goes away: an error or the right bytes, never zeros."""
    from av_driver.fs.adapters import projfs

    repo, files = committed
    monkeypatch.setenv("AV_DRIVER_HOME", str(tmp_path_factory.mktemp("home")))
    point = tmp_path_factory.mktemp("late")
    answer = projfs.Provider.read

    def slow(provider, path, offset, length):  # a busy machine: the callback has not answered yet
        time.sleep(1.5)
        return answer(provider, path, offset, length)

    monkeypatch.setattr(projfs.Provider, "read", slow)
    manager = MountManager(default_adapter("projfs"), wait=30)
    manager.mount({"path": str(point), "repo": {"kind": "local", "root": str(repo)}, "name": "late"})
    reader = subprocess.Popen([sys.executable, "-c", LATE, str(point / "weights.pt")], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, text=True)
    try:
        reader.stdin.write("go\n")
        reader.stdin.flush()
        time.sleep(0.5)  # the read, or the scanner's, is now waiting in a callback
        unmounting = threading.Thread(target=manager.unmount, args=("late",), daemon=True)
        unmounting.start()
        out, _ = reader.communicate(timeout=90)
        unmounting.join(90)
        assert not unmounting.is_alive()
    finally:
        reader.kill()
        manager.unmount_all()
    assert out.strip() in ("error", hashlib.sha256(files["weights.pt"]).hexdigest()), out


LATE = """
import hashlib, sys
sys.stdin.readline()
try:
    with open(sys.argv[1], "rb") as handle:
        print(hashlib.sha256(handle.read()).hexdigest())
except OSError:
    print("error")
"""
