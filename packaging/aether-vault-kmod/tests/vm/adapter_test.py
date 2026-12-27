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


through_module, direct = speed(point / "large.bin"), speed(repo / "large.bin")
other = Path("/tmp/other")
other.mkdir()
try:
    plain = MountManager(default_adapter(None), wait=120)
    plain.mount({"path": str(other), "repo": {"kind": "local", "root": str(repo)}, "name": "f"})
    through_fuse = f"{speed(other / 'large.bin')} MB/s"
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
