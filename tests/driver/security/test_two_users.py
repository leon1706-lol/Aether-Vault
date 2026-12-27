"""Another user of the same machine: cannot read what is cached, and cannot talk to the runtime."""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import pytest

from av_driver.cache.store import Cache
from av_driver.core.files import atomic_write_json

pytestmark = pytest.mark.skipif(os.name == "nt" or os.geteuid() != 0, reason="needs root on Linux to act as a second user")
NOBODY = 65534

PROBE = """
import os, socket, sys
kind, target = sys.argv[1], sys.argv[2]
try:
    if kind == "read":
        open(target, "rb").read()
    elif kind == "list":
        os.listdir(target)
    else:
        link = socket.socket(socket.AF_UNIX)
        link.connect(target)
except PermissionError:
    sys.exit(13)
sys.exit(0)
"""


def as_other_user(kind: str, target) -> int:
    return subprocess.run([sys.executable, "-I", "-c", PROBE, kind, str(target)], user=NOBODY, group=NOBODY,
                          extra_groups=[], cwd="/", timeout=60).returncode


@pytest.fixture
def open_place(monkeypatch):
    """A folder every user may walk into, like a home folder with the usual 755."""
    base = Path(tempfile.mkdtemp(prefix="av-two-users-", dir="/tmp"))
    os.chmod(base, 0o755)
    before = os.umask(0o022)
    monkeypatch.setenv("AV_DRIVER_HOME", str(base / "driver"))
    yield base
    os.umask(before)
    shutil.rmtree(base, ignore_errors=True)


def test_the_cache_and_the_records_are_closed_to_other_users(open_place):
    assert as_other_user("list", open_place) == 0  # the probe itself works
    atomic_write_json(open_place / "driver" / "config.json", {"version": 1})
    cache = Cache(open_place / "elsewhere" / "cache", budget_bytes=10_000)
    source = open_place / "in"
    source.write_bytes(b"secret weights")
    stored = cache.adopt(source, hashlib.sha256(b"secret weights").hexdigest(), "me")
    assert as_other_user("read", stored) == 13
    assert as_other_user("list", open_place / "elsewhere" / "cache") == 13
    assert as_other_user("read", open_place / "driver" / "config.json") == 13
    cache.close()


def test_the_socket_of_the_runtime_is_closed_to_other_users(open_place):
    from av_driver.core import ipc

    server = ipc.Server({}, ipc.load_secret(create=True))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        assert as_other_user("connect", server.address) == 13
        assert as_other_user("read", ipc.run_dir() / "secret") == 13
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)
