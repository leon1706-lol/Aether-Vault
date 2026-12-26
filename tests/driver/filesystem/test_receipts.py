"""The proof of what a mount served: only what was read, partial told apart from full, honest after a crash, checkable."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from av_cli import main
from av_driver import api
from av_driver.errors import DriverError
from av_driver.fs.adapters import default_adapter
from av_driver.fs.manager import MountManager
from av_driver.fs.receipts import Receipt, load, verify
from av_sdk import storage
from av_sdk.storage import FileEntry

from .test_history import ADAPTERS, repository, run  # noqa: F401


def entry(path="a.bin", size=10) -> FileEntry:
    return FileEntry(path, size, "h" * 64, "blob", "file", ())


def test_ranges_become_full_or_partial_and_files_never_read_are_not_listed(tmp_path):
    now = iter(range(1000))
    receipt = Receipt(tmp_path / "r.json", {"mount": "m"}, clock=lambda: float(next(now)))
    receipt.note("c1", entry(), 0, 4)
    receipt.note("c1", entry(), 4, 100)
    receipt.note("c1", entry("b.bin"), 2, 3)
    receipt.note("c1", entry("never.bin"), 0, 0)
    receipt.note("c1", entry("empty", 0), 0, 0)
    files = {f["path"]: f for f in receipt.document()["files"]}
    assert set(files) == {"a.bin", "b.bin", "empty"}
    assert files["a.bin"]["read"] == "full" and files["b.bin"]["read"] == "partial" and files["b.bin"]["bytes"] == 3
    assert load(tmp_path / "r.json")["complete"] is False  # written as it goes
    receipt.flush(complete=True)
    assert load(tmp_path / "r.json")["complete"] is True
    Receipt(None, {}).flush()
    Receipt(tmp_path, {}, clock=lambda: 1e9).flush()  # the target is a folder: a failed write never raises
    (tmp_path / "x.json").write_text("{}")
    with pytest.raises(DriverError):
        load(tmp_path / "x.json")


@pytest.mark.skipif(not ADAPTERS, reason="needs a filesystem driver")
def test_a_real_mount_gives_a_receipt_that_verifies(repository, tmp_path, monkeypatch):  # noqa: F811
    root, _commits = repository
    monkeypatch.chdir(root)
    run("registry", "keygen")
    monkeypatch.chdir(tmp_path)
    point = tmp_path / "point"
    point.mkdir()
    manager = MountManager(default_adapter(ADAPTERS[0]), wait=30)
    record = manager.mount({"path": str(point), "repo": {"kind": "local", "root": str(root)}, "name": "r", "workload": "train"})
    try:
        code = "import sys; print(open(sys.argv[1], 'rb').read().decode())"
        out = subprocess.run([sys.executable, "-c", code, str(point / "sub" / "note.txt")], capture_output=True, text=True, timeout=60)
        assert out.stdout.strip() == "second", out.stderr
        running = manager.receipt("r")
        assert [(f["path"], f["read"]) for f in running["files"]] == [("sub/note.txt", "full")] and running["complete"] is False
    finally:
        manager.unmount_all()
    stored = api.receipt(record["id"])
    assert stored["complete"] is True and stored["workload"] == "train"
    signature = storage.sign_document(stored, root)
    signed = {**stored, "signature": signature}
    target = tmp_path / "signed.json"
    target.write_text(json.dumps(signed))
    good = api.verify_receipt(str(target), str(root))
    assert good["ok"] and good["signed"] and good["checked"] == 1, good
    opened = storage.open_repository(root)
    forged = {**signed, "files": [{**signed["files"][0], "hash": "0" * 64}]}
    bad = verify(forged, opened)
    assert not bad["ok"] and any("signature" in p for p in bad["problems"]) and any("differs" in p for p in bad["problems"])
    missing = verify({**stored, "files": [{**stored["files"][0], "path": "no"}, {**stored["files"][0], "commit": "0" * 64},
                                          {**stored["files"][0], "commit": "0" * 64}]}, opened)
    assert not missing["ok"] and missing["signature"] == "unsigned" and len(missing["problems"]) == 2

    runner = CliRunner()
    written = tmp_path / "out.json"
    shown = runner.invoke(main.cli, ["fs", "receipt", record["id"], "-o", str(written), "--sign"])
    assert shown.exit_code == 0 and "full" in shown.output and "signed" in shown.output, shown.output
    assert runner.invoke(main.cli, ["fs", "receipt", "verify", str(written), "--repo", str(root)]).exit_code == 0
    broken = json.loads(written.read_text())
    broken["commit"] = "1" * 64
    written.write_text(json.dumps(broken))
    assert runner.invoke(main.cli, ["fs", "receipt", "verify", str(written)]).exit_code == 26
    assert runner.invoke(main.cli, ["fs", "receipt", record["id"], "extra"]).exit_code != 0
    Path(written).unlink()


def test_the_signing_commands_say_when_there_is_no_key(repository):  # noqa: F811
    root, _ = repository
    assert storage.sign_document({"a": 1}, root) is None
    assert storage.verify_document({"a": 1})[0] is False


def test_a_receipt_that_is_slow_to_write_is_written_less_often(tmp_path, monkeypatch):
    now, written = [100.0], []

    def slow(path, data):
        written.append(now[0])
        now[0] += 1.0  # this write took a second

    monkeypatch.setattr("av_driver.fs.receipts.atomic_write_json", slow)
    receipt = Receipt(tmp_path / "r.json", {}, clock=lambda: now[0])
    for at in (100.0, 105.0, 120.0, 122.0):
        now[0] = max(now[0], at)
        receipt.note("c1", entry(), 0, 1)
    assert written == [100.0, 122.0]  # the next one waits twenty times the second the first one took


def test_only_one_thread_writes_a_receipt_that_is_due(tmp_path, monkeypatch):
    written = []
    receipt = Receipt(tmp_path / "r.json", {})

    def while_writing(path, data):
        written.append(1)
        if len(written) == 1:
            receipt.note("c1", entry("b.bin"), 0, 1)  # another reader, in the middle of the write

    monkeypatch.setattr("av_driver.fs.receipts.atomic_write_json", while_writing)
    receipt.note("c1", entry(), 0, 1)
    assert written == [1]
