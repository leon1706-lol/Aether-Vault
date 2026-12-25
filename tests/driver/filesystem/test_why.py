"""`av fs why`: what made a read slow, from the records the read path keeps anyway."""
from __future__ import annotations

import json
import subprocess
import sys

import pytest
from click.testing import CliRunner

from av_cli import main
from av_driver import api
from av_driver.errors import DriverError
from av_driver.fs import why
from av_driver.fs.adapters import default_adapter
from av_driver.fs.manager import MountManager
from av_sdk.storage import FileEntry, Piece

from .test_history import repository  # noqa: F401

ENTRY = FileEntry("m.bin", 20, "h", "blob", "layered", (Piece("a" * 64, 0, 10, "x"), Piece("b" * 64, 10, 10, "y")))


def transfer(digest: str, waited=0.0, fetching=0.0, checking=0.0, compressed=False) -> dict:
    return {"digest": digest, "bytes": 10, "waited": waited, "fetching": fetching, "checking": checking, "compressed": compressed}


def test_the_largest_share_names_the_cause():
    other = transfer("c" * 64, fetching=99)
    assert why.explain(ENTRY, None, [other], False)["cause"] == "nothing"
    for kwargs, remote, cause in ((dict(fetching=2), False, "disk"), (dict(fetching=2), True, "network"),
                                  (dict(fetching=2, compressed=True), False, "decompressing"), (dict(waited=3), False, "waiting"),
                                  (dict(checking=4, fetching=1), False, "checking")):
        report = why.explain(ENTRY, None, [transfer("a" * 64, **kwargs), other], remote)
        assert report["cause"] == cause and report["advice"] == why.ADVICE[cause] and report["fetched_parts"] == 1


def test_a_few_milliseconds_are_not_called_slow():
    report = why.explain(ENTRY, None, [transfer("a" * 64, fetching=0.005, checking=0.001)], False)
    assert report["cause"] == "nothing" and report["fetched_parts"] == 1 and report["seconds"]["disk"] == 0.005


def test_a_program_that_works_between_reads_is_named():
    times = why.FileTimes()
    times.note(0.0, 0.1, 5)
    times.note(2.1, 2.2, 5)
    times.note(100.0, 100.1, 5)  # a pause this long is not work on the file
    report = why.explain(ENTRY, times, [], False)
    assert report["cause"] == "program" and report["reads"] == 3 and report["bytes"] == 15 and round(times.between, 3) == 2.0
    quick = why.FileTimes()
    quick.note(0.0, 1.0, 5)
    assert why.explain(ENTRY, quick, [], False)["cause"] == "nothing"


@pytest.mark.skipif(default_adapter(None) is None, reason="needs a filesystem driver")
def test_on_a_real_mount(repository, tmp_path, monkeypatch):  # noqa: F811
    root, _ = repository
    point = tmp_path / "w"
    point.mkdir()
    manager = MountManager(wait=30)
    manager.mount({"path": str(point), "repo": {"kind": "local", "root": str(root)}, "name": "w"})
    try:
        subprocess.run([sys.executable, "-c", "import sys; open(sys.argv[1], 'rb').read()", str(point / "sub" / "note.txt")],
                       check=True, timeout=60)
        report = manager.why("w", "sub/note.txt")
        assert report["reads"] >= 1 and report["fetched_parts"] == 1 and report["slowest"][0]["bytes"] == len("second") <= report["bytes"]
        with pytest.raises(DriverError):
            manager.why("w", "no/such")
        monkeypatch.setattr(api, "mounts", manager.listing)
        monkeypatch.setattr(api, "_call", lambda method, params: manager.why(params["target"], params["file"]))
        assert api.why(str(point / "sub" / "note.txt"))["file"] == "sub/note.txt"
        with pytest.raises(DriverError):
            api.why(str(tmp_path / "elsewhere"))
        runner = CliRunner()
        shown = runner.invoke(main.cli, ["fs", "why", str(point / "sub" / "note.txt")])
        assert "Mostly:" in shown.output, shown.output
        out = json.loads(runner.invoke(main.cli, ["--output", "json", "fs", "why", str(point / "sub" / "note.txt")]).output)
        assert out["data"]["file"] == "sub/note.txt"
    finally:
        manager.unmount_all()
