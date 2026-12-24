"""The eleven compatibility steps of the AV Driver concept (section 17.1), with the real commands and a real mount.
Installing and removing the packages themselves is the `driver-install` CI job's part."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys

import pytest

from av_driver.fs.adapters import default_adapter

pytestmark = pytest.mark.skipif(default_adapter() is None, reason="needs a filesystem driver (FUSE or Dokany)")

_HASH = ("import hashlib, json, os, sys; top = sys.argv[1]\n"
         "print(json.dumps({os.path.relpath(os.path.join(b, n), top).replace(os.sep, '/'):"
         " hashlib.sha256(open(os.path.join(b, n), 'rb').read()).hexdigest() for b, _d, names in os.walk(top) for n in names}))")


def test_a_lite_repository_through_main_and_back(tmp_path, driver_home):
    repo = tmp_path / "repo"
    repo.mkdir()

    def av(*args, edition="lite", run_id=None, expect=0, folder=repo):
        env = {**os.environ, "AV_CLIENT_EDITION": edition, "AV_NO_DAEMON": "1", "AV_DRIVER_HOME": str(driver_home)}
        env.pop("AV_RUN_ID", None)
        if run_id:
            env["AV_RUN_ID"] = run_id
        command = [sys.executable, "-c", "from av_cli.main import cli; cli()", "--output", "json", *args]
        done = subprocess.run(command, cwd=folder, env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=180)
        assert done.returncode == expect, f"av {' '.join(args)}: {done.returncode} {done.stdout} {done.stderr}"
        lines = done.stdout.strip().splitlines()
        return json.loads(lines[-1]) if lines else {}

    def hashes(folder):  # read by another program, as any application would
        done = subprocess.run([sys.executable, "-I", "-c", _HASH, str(folder)], capture_output=True, text=True, timeout=120, check=True)
        return json.loads(done.stdout)

    def mounted(name, edition):
        point = tmp_path / name
        point.mkdir()
        av("fs", "mount", str(point), "--repo", str(repo), "--ref", "main", edition=edition)
        return point

    def head(edition):
        return av("log", edition=edition)["data"]

    # 1: a repository made with AV Lite, pointing at a registry that is not there
    av("init", "--mode", "local", "--yes", "--no-repl")
    (repo / "model.bin").write_bytes(os.urandom(2_000_000))
    (repo / "notes.txt").write_bytes(b"first\n")
    av("add", ".")
    av("commit", "-m", "one", "--no-upload")
    committed = {name: hashlib.sha256((repo / name).read_bytes()).hexdigest() for name in ("model.bin", "notes.txt")}
    lite_log = head("lite")
    try:
        # 2 to 5: the Driver, a mount, every byte checked, unmount, the repository opens as before
        av("driver", "enable", "fs")
        point = mounted("lite-mount", "lite")
        assert hashes(point) == committed
        av("fs", "unmount", str(point))
        assert head("lite") == lite_log
        # 6 to 8: AV Main on the same repository, without making it again
        point = mounted("main-mount", "main")
        assert hashes(point) == committed
        assert head("main") == lite_log
        # 9: an AV Main integration: the receipt of what was read, stored under a run
        av("fs", "receipt", str(point), "--attach-run", "compat-run", edition="lite", expect=27)
        attached = av("fs", "receipt", str(point), "--attach-run", "compat-run", edition="main")
        assert attached["data"]["attached"]["commit"]
        av("fs", "unmount", str(point), edition="main")
    finally:
        av("driver", "stop", edition="main")
    # 10 and 11: AV Lite again: everything is there, and what Main wrote is kept, without main having moved
    branch = attached["data"]["attached"]["branch"]
    assert (repo / ".av" / "refs" / "heads" / branch).read_text(encoding="utf-8").strip() == attached["data"]["attached"]["commit"]
    assert head("lite") == lite_log
    point = tmp_path / "again"
    point.mkdir()
    av("fs", "mount", str(point), "--repo", str(repo), "--ref", branch)
    try:
        found = hashes(point)
        assert found.pop("receipts/compat-run.json") and found == committed
        av("fs", "unmount", str(point))
    finally:
        av("driver", "stop")
    av("fsck")
