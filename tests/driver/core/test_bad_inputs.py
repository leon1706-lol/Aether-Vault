"""Model files, source listings, job files and archives that are not what they claim."""
from __future__ import annotations

import io
import json
import struct
import tarfile
import zipfile
from types import SimpleNamespace

import pytest

from av_driver import jobs
from av_driver.errors import DriverError
from av_driver.fs import archives as archives_mod
from av_driver.fs import checkpoints
from av_driver.lake.listing import ListingTree
from av_sdk import storage


def test_a_checkpoint_never_goes_to_a_protected_or_checked_out_branch(tmp_path):
    repository = SimpleNamespace(current_branch=lambda: "here")
    assert "never" in checkpoints.refusal(repository, "main") and "checked out" in checkpoints.refusal(repository, "here")
    assert checkpoints.refusal(repository, "runs/a") is None


@pytest.mark.parametrize("data", [b"", b"short", struct.pack("<Q", 1 << 40), struct.pack("<Q", 4) + b"nope",
                                  struct.pack("<Q", 9) + b'{"a": {}}'])
def test_an_unfinished_model_file_is_not_a_checkpoint(tmp_path, data):
    path = tmp_path / "m.safetensors"
    path.write_bytes(data)
    assert not checkpoints.valid("m.safetensors", path)
    assert checkpoints.valid("notes.txt", path)


def entry(path, size=1):
    return SimpleNamespace(path=path, size=size, version="v")


@pytest.mark.parametrize("paths,fold,why", [(["../x"], False, "cannot show"), (["a", "a/b"], False, "both as a file"),
                                            (["A", "a"], True, "only in case")])
def test_a_listing_the_mount_cannot_show_is_refused(tmp_path, paths, fold, why):
    tree = ListingTree(tmp_path / "l.sqlite", 0.0)
    with pytest.raises(DriverError, match=why):
        tree.fill([entry(p) for p in paths], fold_case=fold)
    assert tree.node(999) is None
    tree.remove()


def bundle(**more):
    return {"version": 1, "schema": jobs.SCHEMA, "job": "0" * 16, "repo": "r", "commit": "c", "files": [], "expires": 10, **more}


def test_job_signatures_are_checked(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "sign_document", lambda document, root: {"public_key": "aa", "value": "v"})
    sealed = jobs.finish(bundle(), "root", tmp_path / "job.json")
    assert sealed["signature"]["public_key"] == "aa"
    monkeypatch.setattr(storage, "verify_document", lambda document: (True, ""))
    assert jobs.checked(sealed, signer="aa") == {"signed": True, "signer": "aa", "released": False}
    with pytest.raises(DriverError, match="another key"):
        jobs.checked(sealed, signer="bb")
    monkeypatch.setattr(storage, "verify_document", lambda document: (False, "tampered"))
    with pytest.raises(DriverError, match="does not hold"):
        jobs.checked(sealed)
    (tmp_path / "bad.json").write_text(json.dumps({**sealed, "job": "../x"}))
    with pytest.raises(DriverError, match="wrong form"):
        jobs.load(tmp_path / "bad.json")


def test_archives_that_would_leave_their_folder_or_grow_too_large_are_refused(monkeypatch):
    reader = archives_mod.Archives(lambda *a: b"")

    def zip_of(name):
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as made:
            made.writestr(name, "x")
        out.seek(0)
        return out

    def tar_of(name):
        out = io.BytesIO()
        with tarfile.open(fileobj=out, mode="w") as made:
            info = tarfile.TarInfo(name)
            info.size = 1
            made.addfile(info, io.BytesIO(b"x"))
        out.seek(0)
        return out

    for build, read in ((zip_of, reader._zip), (tar_of, reader._tar)):
        with pytest.raises(DriverError, match="leave its folder"):
            read(build("../up"))
        monkeypatch.setattr(archives_mod.archive, "MEMBERS", 0)
        with pytest.raises(DriverError, match="more than"):
            read(build("fine"))
        monkeypatch.undo()
