"""A real FUSE mount of a real repository snapshot, read by ordinary programs. Runs where /dev/fuse and mfusepy exist (the Linux
container job); everywhere else it is skipped, and the adapter-neutral behaviour is covered by test_host.py."""
from __future__ import annotations

import errno
import hashlib
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

mfusepy = pytest.importorskip("mfusepy")
pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux") or not os.path.exists("/dev/fuse"), reason="needs Linux with /dev/fuse")

from av_cli.main import cli  # noqa: E402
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
    thread = threading.Thread(target=linux.mount, args=(host, str(point)), daemon=True)
    thread.start()
    for _ in range(100):
        if os.path.ismount(point):
            break
        time.sleep(0.1)
    assert os.path.ismount(point)
    yield point, snapshot, host
    subprocess.run(["fusermount3", "-u", str(point)], check=False)
    thread.join(10)
    engine.close()
    cache.close()


def test_every_file_reads_as_the_commit_says(mounted):
    point, snapshot, _ = mounted
    for path, entry in snapshot.files.items():
        data = (point / path).read_bytes()
        assert len(data) == entry.size and hashlib.sha256(data).hexdigest() == entry.hash
    assert sorted(p.name for p in point.iterdir()) == ["data", "empty.txt", "train.py"]
    assert (point / "data" / "a.dat").stat().st_mtime == snapshot.timestamp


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
