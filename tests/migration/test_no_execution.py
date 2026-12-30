"""Nothing a source brings is run: no hook, no program named in its Git settings, no pickle."""
import pickle
import shutil
import subprocess
import sys

import pytest

from av_integrations.migration import engine, plan

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="needs git")


class Runs:
    """Unpickling this writes the marker."""

    def __init__(self, marker):
        self.marker = marker

    def __reduce__(self):
        return (open, (str(self.marker), "w"))


def git(folder, *args):
    subprocess.run(["git", "-c", "user.name=a", "-c", "user.email=a@b", *args], cwd=folder, check=True, capture_output=True)


def test_a_hostile_repository_is_only_read(tmp_path):
    source, target, marker = tmp_path / "source", tmp_path / "target", tmp_path / "ran"
    source.mkdir()
    target.mkdir()
    git(source, "init", "-q", "-b", "main")
    (source / "model.pkl").write_bytes(pickle.dumps(Runs(marker)))
    (source / "a.bin").write_bytes(b"one")
    (source / ".gitattributes").write_text("*.bin filter=evil diff=evil\n")
    git(source, "add", ".")
    git(source, "commit", "-q", "-m", "one")

    evil = f'"{sys.executable}" -c "open({str(marker)!r}.replace(chr(92), chr(47)), \'w\')"'.replace("\\", "/")
    for key in ("core.fsmonitor", "diff.external", "diff.evil.textconv", "filter.evil.clean", "filter.evil.smudge",
                "filter.evil.process", "core.pager", "core.sshCommand"):
        git(source, "config", key, evil)
    for name in ("pre-commit", "post-checkout", "post-index-change", "reference-transaction", "post-upload-pack"):
        hook = source / ".git" / "hooks" / name
        hook.write_text(f"#!/bin/sh\necho ran > '{marker.as_posix()}'\n", newline="\n")
        hook.chmod(0o755)

    made = engine.make_plan(str(source), "git", plan.options())
    identifier = engine.prepare(target, made).id
    done = engine.run(target, identifier)
    assert done["state"] == "finalised" and not marker.exists()
    engine.verify(target, identifier, against_source=True)
    assert not marker.exists()
    git(source, "status")  # the same settings do run when a person works there, so the trap was armed
    assert marker.exists()
