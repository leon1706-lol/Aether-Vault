"""Verified copies for places without a filesystem driver, and the one-mount process of the node plugin."""
from __future__ import annotations

import json
import signal
import threading

import pytest
from click.testing import CliRunner

from av_cli.main import cli
from av_driver.container import mountproc, staged
from av_driver.errors import DriverError


@pytest.fixture()
def versioned(repo):
    (repo / "a.txt").write_bytes(b"alpha\n")
    (repo / "sub").mkdir()
    (repo / "sub" / "b.bin").write_bytes(b"\x01" * 100_000)
    (repo / "empty").write_bytes(b"")
    for args in (["add", "."], ["commit", "-m", "one", "--no-upload"]):
        assert CliRunner().invoke(cli, args).exit_code == 0
    return repo


def test_export_writes_every_file_verified_and_read_only(versioned, tmp_path):
    out = tmp_path / "out"
    done = staged.export({"kind": "local", "root": str(versioned)}, "HEAD", out)
    assert done["files"] == 3 and done["bytes"] == 100_006
    assert (out / "sub" / "b.bin").read_bytes() == b"\x01" * 100_000 and (out / "empty").read_bytes() == b""
    assert not (out / "a.txt").stat().st_mode & 0o222
    with pytest.raises(DriverError, match="is not empty"):
        staged.export({"kind": "local", "root": str(versioned)}, "HEAD", out)


class Held:
    def __init__(self, refuse=None):
        self.refuse, self.calls = refuse, []

    def mount(self, spec):
        if self.refuse:
            raise self.refuse
        self.calls.append(("mount", spec))
        return {"id": "m1", "commit": "c" * 64, "path": spec["path"]}

    def renew(self, key, token):
        self.calls.append(("renew", key, token))

    def totals(self):
        return {"mounts": 1, "served_bytes_total": 7}

    def unmount(self, key):
        self.calls.append(("unmount", key))


class Ticks(threading.Event):
    """Runs the next step at every wait, then stops."""

    def __init__(self, steps):
        super().__init__()
        self.steps = list(steps)

    def wait(self, timeout=None):
        if not self.steps:
            return True
        self.steps.pop(0)()
        return False


def spec_of(tmp_path):
    credential = tmp_path / "credential"
    credential.write_text("first\n")
    return {"path": str(tmp_path / "m"), "repo": {"kind": "remote", "url": "u", "project": "p"}, "ref": "main",
            "credential_file": str(credential), "status_file": str(tmp_path / "status.json")}, credential


def test_the_mount_process_reports_renews_and_unmounts(tmp_path):
    spec, credential = spec_of(tmp_path)
    held = Held()
    steps = [lambda: None, lambda: credential.write_text("second"), lambda: credential.unlink()]
    assert mountproc.serve(spec, Ticks(steps), held) == 0
    mounted = held.calls[0][1]
    assert mounted["repo"]["token"] == "first" and "credential_file" not in mounted and "status_file" not in mounted
    assert held.calls[1:] == [("renew", "m1", "second"), ("unmount", "m1")]
    status = json.loads((tmp_path / "status.json").read_text())
    assert status["ok"] is True and status["totals"]["served_bytes_total"] == 7


def test_a_refused_mount_is_written_down_and_is_the_exit_code(tmp_path):
    spec, _ = spec_of(tmp_path)
    spec.pop("credential_file")
    refused = DriverError("access_denied", "no")
    assert mountproc.serve(spec, Ticks([]), Held(refused)) == refused.exit_code
    assert json.loads((tmp_path / "status.json").read_text())["reason"] == "access_denied"


def test_main_reads_the_spec_and_stops_on_a_signal(tmp_path, monkeypatch, capsys):
    assert mountproc.main([]) == 2 and "usage" in capsys.readouterr().err
    spec, _ = spec_of(tmp_path)
    (tmp_path / "spec.json").write_text(json.dumps(spec))
    handlers = {}
    monkeypatch.setattr(signal, "signal", lambda number, handler: handlers.__setitem__(number, handler))

    def serve(read, stop):
        handlers[signal.SIGTERM]()
        assert read == spec and stop.is_set()
        return 0

    monkeypatch.setattr(mountproc, "serve", serve)
    assert mountproc.main([str(tmp_path / "spec.json")]) == 0
