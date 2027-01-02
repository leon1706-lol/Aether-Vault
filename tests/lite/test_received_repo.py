"""A repository folder from someone else cannot write outside itself or run code."""
from __future__ import annotations

import hashlib
import os
import subprocess
import sys

import pytest

from python.av_engine import journal

from .test_native_net import plain, serve  # noqa: F401 - serve is a fixture

HEX = "a" * 64
GOOD = {"commit": {"hash": HEX, "tree": {}}, "ref": "refs/heads/main", "old": "", "queue": []}


@pytest.mark.parametrize("change", [
    {"ref": "../../escaped"}, {"ref": "refs/heads/../../../escaped"}, {"ref": "config"},
    {"commit": {"hash": "../../escaped", "tree": {}}}, {"commit": {"hash": "start calc", "tree": {}}},
    {"old": "x\ny"}, {"queue": [{"remote": 3}]}, {"queue": None},
])
def test_a_forged_journal_record_is_not_replayed(repo, tmp_path, change):
    journal.append(repo, {**GOOD, **change})
    assert journal.read(repo) == [] and journal.recover(repo) == 0
    assert not (repo.parent / "escaped").exists() and not (tmp_path / "escaped").exists()


def test_a_sound_record_is_replayed_and_damage_ends_the_journal(repo):
    journal.append(repo, GOOD)
    body = b"not json"
    with open(journal.path(repo), "ab") as handle:
        handle.write(journal._HEADER.pack(len(body), hashlib.sha256(body).digest()) + body)
    assert journal.read(repo) == [GOOD]
    journal.recover(repo)
    assert (repo / ".av" / "refs" / "heads" / "main").read_text() == HEX


def test_installing_main_ignores_modules_in_the_current_folder(repo, av, monkeypatch):
    from python.av_areas.system.service import edition as cmd_edition

    seen = []

    def run(command, **kwargs):
        seen.append(kwargs["cwd"])
        assert os.listdir(kwargs["cwd"]) == [] and os.path.abspath(kwargs["cwd"]) != str(repo)
        return subprocess.CompletedProcess(command, 1, "", "no network here")

    (repo / "pip.py").write_text("raise SystemExit('planted')")
    monkeypatch.setattr(cmd_edition.editions, "main_installed", lambda: False)
    monkeypatch.setattr(cmd_edition.subprocess, "run", run)
    av("upgrade", "apply", "--yes", code=15)
    assert len(seen) == 2


@pytest.mark.skipif(sys.platform == "win32", reason="creating links needs privileges on Windows")
def test_a_linked_part_file_is_removed_not_followed(serve, tmp_path):
    from python.av_engine.client import VaultClient

    data = b"object bytes"
    victim = tmp_path / "victim"
    victim.write_text("keep me")
    (tmp_path / "object.part").symlink_to(victim)
    server = serve(lambda *request: plain(data))
    assert VaultClient(server.url).download_object(hashlib.sha256(data).hexdigest(), tmp_path / "object")
    assert (tmp_path / "object").read_bytes() == data and victim.read_text() == "keep me"
