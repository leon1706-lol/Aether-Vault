# SPDX-License-Identifier: GPL-2.0-only
"""Runs inside the test machine with the module loaded: the real AV Driver serves a version through `--adapter kernel`."""
import hashlib
import json
import mmap
import os
import random
import struct
import subprocess
import sys
import time
from pathlib import Path

repo, point = Path("/tmp/repo"), Path("/tmp/point")
repo.mkdir()
point.mkdir()


def av(*args):
    subprocess.run([sys.executable, "-m", "av_cli.main", *args], cwd=repo, check=True, capture_output=True, text=True)


rng = random.Random(3)
header, body, offset = {}, b"", 0
for n in range(6):
    data = rng.randbytes(300_000 + n)
    header[f"layer{n}"] = {"dtype": "U8", "shape": [len(data)], "data_offsets": [offset, offset + len(data)]}
    body, offset = body + data, offset + len(data)
text = json.dumps(header).encode()
files = {"model.safetensors": struct.pack("<Q", len(text)) + text + body, "notes/read me.txt": b"hello\n", "empty": b"",
         "large.bin": rng.randbytes(32 << 20)}
RUNS = int(os.environ.get("AVFS_SPEED_RUNS", "0"))  # more than 0: the full speed comparison, over this many runs
if RUNS:
    files["large.bin"] = rng.randbytes(256 << 20)
    files.update({f"small/{n:05d}": rng.randbytes(4096) for n in range(2000)})
av("init", "--mode", "local", "--yes", "--no-repl")
config = json.loads((repo / ".av" / "config").read_text())
config["lfs_threshold_mb"] = 1
(repo / ".av" / "config").write_text(json.dumps(config))
for name, data in files.items():
    (repo / name).parent.mkdir(parents=True, exist_ok=True)
    (repo / name).write_bytes(data)
av("add", ".")
av("commit", "-m", "one", "--no-upload")

from av_driver.fs.adapters import default_adapter  # noqa: E402
from av_driver.fs.manager import MountManager  # noqa: E402

adapter = default_adapter("kernel")
assert adapter is not None, "the module is not seen"
manager = MountManager(adapter, wait=120)
record = manager.mount({"path": str(point), "repo": {"kind": "local", "root": str(repo)}, "adapter": "kernel", "name": "k"})
assert record["adapter"] == "kernel"
assert "avfs_lite" in Path("/proc/mounts").read_text()
for name, data in files.items():
    assert hashlib.sha256((point / name).read_bytes()).digest() == hashlib.sha256(data).digest(), name
    assert (point / name).stat().st_size == len(data)
with open(point / "model.safetensors", "rb") as handle, mmap.mmap(handle.fileno(), 0, prot=mmap.PROT_READ) as view:
    assert view[-1000:] == files["model.safetensors"][-1000:]
try:
    (point / "new").write_text("x")
    raise AssertionError("the kernel path accepted a write")
except OSError as error:
    assert error.errno == 30, error
# the copies live on an ext4 with fs-verity, so the kernel itself refuses to change them
import fcntl  # noqa: E402

sealed = 0
for copy in Path(os.environ["AV_DRIVER_HOME"]).rglob("*"):
    if copy.is_file():
        with open(copy, "rb") as handle:
            try:
                flags = struct.unpack("I", fcntl.ioctl(handle, 0x80086601, struct.pack("I", 0)))[0]  # FS_IOC_GETFLAGS
            except OSError:
                continue
        sealed += bool(flags & 0x00100000)  # FS_VERITY_FL
assert sealed >= 2, f"fs-verity was not used ({sealed})"


def speed(path):
    """MB/s of a whole read, the best of three: the first one fills whatever is cached on the way."""
    best = 0.0
    for _ in range(3):
        started = time.perf_counter()
        with open(path, "rb", buffering=0) as handle:
            while handle.read(1 << 20):
                pass
        best = max(best, len(files["large.bin"]) / 1e6 / (time.perf_counter() - started))
    return round(best)


def read_all(path):
    with open(path, "rb", buffering=0) as handle:
        while handle.read(1 << 20):
            pass
    return len(files["large.bin"]) / 1e6


def read_random(path):
    """4 KiB at 2,000 places; the result is thousands of reads."""
    places = random.Random(5)
    handle = os.open(path, os.O_RDONLY)
    for _ in range(2000):
        os.pread(handle, 4096, places.randrange(0, len(files["large.bin"]) - 4096))
    os.close(handle)
    return 2.0


MAPPED = """
import mmap, sys, time
started = time.perf_counter()
with open(sys.argv[1], "rb") as handle, mmap.mmap(handle.fileno(), 0, prot=mmap.PROT_READ) as view:
    for at in range(0, len(view), 1 << 20):
        view[at:at + (1 << 20)]
    print(len(view) / 1e6 / (time.perf_counter() - started))
"""


def read_mapped(path):
    """In a process of its own, which gives its own rate: a page fault holds the interpreter's lock, which a mount served
    from this process needs to answer it."""
    return float(subprocess.run([sys.executable, "-c", MAPPED, str(path)], check=True, capture_output=True, text=True,
                                timeout=300).stdout)


def read_small(path):
    for n in range(2000):
        with open(path.parent / "small" / f"{n:05d}", "rb", buffering=0) as handle:
            handle.read()
    return 2.0


def measure(label, path):
    for name, unit, task in (("sequential", "MB/s", read_all), ("random 4 KiB", "thousand reads/s", read_random),
                             ("mmap", "MB/s", read_mapped), ("small files", "thousand files/s", read_small)):
        for cold in (True, False):
            rates = []
            if not cold:
                task(path)
            for _ in range(RUNS):
                if cold:
                    os.sync()
                    Path("/proc/sys/vm/drop_caches").write_text("3\n")
                started = time.perf_counter()
                done = task(path)
                rates.append(done if task is read_mapped else done / (time.perf_counter() - started))
            rates.sort()
            print(f"AVFS: BENCH {label} | {name} | {'cold' if cold else 'warm'} | {rates[len(rates) // 2]:.1f} "
                  f"({rates[0]:.1f}-{rates[-1]:.1f}) {unit}", flush=True)


through_module, direct = speed(point / "large.bin"), speed(repo / "large.bin")
if RUNS:
    plain_files = Path("/var/lib/plain")  # on the same disk as the module's copies: /tmp is memory
    for name in ("large.bin", *(n for n in files if n.startswith("small/"))):
        (plain_files / name).parent.mkdir(parents=True, exist_ok=True)
        (plain_files / name).write_bytes(files[name])
    measure("module", point / "large.bin")
    measure("direct", plain_files / "large.bin")
other = Path("/tmp/other")
other.mkdir()
try:
    plain = MountManager(default_adapter(None), wait=120)
    plain.mount({"path": str(other), "repo": {"kind": "local", "root": str(repo)}, "name": "f"})
    through_fuse = f"{speed(other / 'large.bin')} MB/s"
    if RUNS:
        measure("fuse", other / "large.bin")
    plain.unmount("f")
except Exception as error:  # the machine may have no FUSE: the comparison is then not made
    through_fuse = f"not measured ({error})"
print(f"AVFS: SPEED module {through_module} MB/s, FUSE {through_fuse}, the file itself {direct} MB/s", flush=True)
held = open(point / "model.safetensors", "rb")
manager.unmount("k")
assert "avfs_lite" not in Path("/proc/mounts").read_text()
assert held.read(100) == files["model.safetensors"][:100]  # an open file keeps its bytes after the detach
held.close()
print("AVFS: PASS", flush=True)
