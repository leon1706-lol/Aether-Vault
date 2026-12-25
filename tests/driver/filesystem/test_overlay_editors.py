"""An editable folder on a real mount, used the way editors save: rewrite in place, write beside and rename over, keep a
backup; a rename that changes only the case; and a commit while a program still has a file open."""
from __future__ import annotations

import subprocess
import sys

import pytest

from av_driver.errors import DriverError
from av_driver.fs.adapters import default_adapter
from av_driver.fs.manager import MountManager
from av_sdk import storage

from av_driver.fs.tree import ROOT

from .test_history import ADAPTERS, repository  # noqa: F401
from .test_overlay import env, read_all  # noqa: F401

# Runs apart from the process that serves the mount.
EDITS = r"""
import os, sys
from pathlib import Path
folder = Path(sys.argv[1]) / "sub"
note = folder / "note.txt"
reader = open(note, "rb")
before = reader.read()
note.write_bytes(b"notepad: rewritten in place\n")                     # Notepad
reader.close()  # an already open reader may keep the old content, as with overlayfs
(folder / "note.txt.tmp").write_bytes(b"code: written beside\n")        # VS Code
os.replace(folder / "note.txt.tmp", note)
assert note.read_bytes() == b"code: written beside\n"
os.rename(note, folder / "note.txt~")                                   # vim with a backup
note.write_bytes(b"vim: new file\n")
os.remove(folder / "note.txt~")
os.remove(note); note.write_bytes(b"deleted and made again\n")
os.rename(note, folder / "Note.txt")                                    # only the case changes
if os.name == "nt":  # replacing a name spelt differently must not leave two spellings
    (folder / "other.txt").write_bytes(b"other"); os.replace(folder / "other.txt", folder / "NOTE.TXT")
    assert [p.name for p in folder.iterdir()] == ["NOTE.TXT"]
    os.rename(folder / "NOTE.TXT", folder / "Note.txt"); (folder / "Note.txt").write_bytes(b"deleted and made again\n")
assert sorted(p.name for p in folder.iterdir()) == ["Note.txt"], list(folder.iterdir())
assert (folder / "Note.txt").read_bytes() == b"deleted and made again\n" and before
"""

WRITABLE = [name for name in ADAPTERS if name != "projfs"]

HOLD = "import sys; f = open(sys.argv[1], 'rb'); print('open', flush=True); sys.stdin.readline()"


@pytest.mark.skipif(not WRITABLE, reason="needs a filesystem driver that can write: ProjFS mounts are read-only")
def test_editor_saves_and_a_commit_with_an_open_file(repository, tmp_path):  # noqa: F811
    root, _ = repository
    point = tmp_path / "point"
    point.mkdir()
    manager = MountManager(default_adapter(WRITABLE[0]), wait=30)
    manager.mount({"path": str(point), "repo": {"kind": "local", "root": str(root)}, "mode": "overlay", "name": "edit"})
    try:
        subprocess.run([sys.executable, "-c", EDITS, str(point)], check=True, timeout=60)
        held = subprocess.Popen([sys.executable, "-c", HOLD, str(point / "sub" / "Note.txt")], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, text=True)
        try:
            assert held.stdout.readline().strip() == "open"
            with pytest.raises(DriverError) as caught:
                manager.commit("edit", "saved", "edited")
            assert "open" in str(caught.value)
            made = manager.commit("edit", "saved", "edited", allow_open=True)
        finally:
            held.communicate("\n", timeout=30)
    finally:
        manager.unmount_all()
    files = storage.open_repository(root).resolve("edited").files
    assert "sub/Note.txt" in files and "sub/note.txt" not in files and made


def test_what_a_program_writes_after_an_allowed_commit_is_kept(env):  # noqa: F811
    make, snap, _ = env
    host = make()
    handle = host.create(host.lookup(ROOT, "models"), "log.txt")
    host.write(handle, 0, b"one")
    reading = host.open(host.lookup(ROOT, "README.md"))
    host.rebase(snap)  # as after `fs commit --allow-open`
    host.write(handle, 3, b" two")
    assert host.read(reading, 0, 100) == b"hello world\n"
    host.release(handle)
    host.release(reading)
    assert read_all(host, "models/log.txt") == b"one two" and "models/log.txt" in host.diff()["added"]
    assert read_all(make(), "models/log.txt") == b"one two"  # and after a restart
